"""Evaluación completa: exactitud de estructura, calibración, ruido y latencia.

La métrica que decide es la exactitud de estructura: toda la salida tiene que
coincidir, no una cabeza suelta. Las demás métricas existen para explicar dónde
falla y cuánto se puede confiar en la confianza.

La temperatura de cada cabeza se ajusta **solo en dev**. El test no se toca para
elegir nada; si se tocara, el número dejaría de estimar generalización.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import torch
from torch.nn import functional as F

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from corpus import perturb  # noqa: E402
from corpus import spec as spec_module  # noqa: E402
from model import data as data_module  # noqa: E402
from model import decode as decode_module  # noqa: E402
from model import predict as predict_module  # noqa: E402
from model.nets import CortexNet  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
HEADS = (
    "skill", "place", "condition", "magnitude", "distance",
    "angle", "direction", "standoff", "target", "heading", "repetitions",
)
ECE_BINS = 15


def load_run(
    run_dir: Path,
) -> tuple[CortexNet, list[str], list[str], dict, spec_module.Spec]:
    """Compatibilidad: la carga vive en `model.predict`."""
    return predict_module.load_run(run_dir)


@torch.no_grad()
def logits_for(
    model: CortexNet,
    rows: list[dict],
    vocab_index: dict[str, int],
    char_index: dict[str, int],
    spec: spec_module.Spec,
    *,
    gold_clauses: bool = True,
):
    prepared = [
        predict_module.prepare_row(row, spec, gold_clauses=gold_clauses)
        for row in rows
    ]
    batch, _ = data_module.tensorize(
        prepared, vocab_index, char_index, spec, label_rows=rows
    )
    outputs: dict[str, list[torch.Tensor]] = defaultdict(list)
    for start in range(0, len(rows), 512):
        chunk = model(
            batch.tokens[start : start + 512],
            batch.chars[start : start + 512],
            batch.clause_mask[start : start + 512],
        )
        for key, value in chunk.items():
            outputs[key].append(value)
    return {key: torch.cat(values, dim=0) for key, values in outputs.items()}, batch


def _valid(logits: torch.Tensor, labels: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    mask = labels != data_module.IGNORE
    return logits[mask], labels[mask]


def calibrate_temperatures(
    outputs: dict[str, torch.Tensor],
    batch: data_module.Batch,
) -> dict[str, float]:
    """Temperatura por cabeza que minimiza la NLL en dev."""
    grid = [0.4 + 0.05 * step for step in range(33)]
    temperatures: dict[str, float] = {}
    for head in (*HEADS, "n_cmds", "relation", "intent"):
        if head in data_module.SLOT_FIELDS:
            logits = outputs[head].reshape(-1, outputs[head].shape[-1])
            labels = batch.slots[head].reshape(-1)
        else:
            logits = outputs[head]
            labels = batch.relation if head == "relation" else getattr(batch, head)
        logits, labels = _valid(logits, labels)
        if len(labels) == 0:
            temperatures[head] = 1.0
            continue
        best = (float("inf"), 1.0)
        for temperature in grid:
            nll = float(F.cross_entropy(logits / temperature, labels).item())
            if nll < best[0]:
                best = (nll, temperature)
        temperatures[head] = round(best[1], 3)
    return temperatures


def _macro_f1(expected: list[int], predicted: list[int], n_classes: int) -> float:
    scores = []
    for label in range(n_classes):
        tp = sum(1 for e, p in zip(expected, predicted, strict=True) if e == label and p == label)
        fp = sum(1 for e, p in zip(expected, predicted, strict=True) if e != label and p == label)
        fn = sum(1 for e, p in zip(expected, predicted, strict=True) if e == label and p != label)
        if tp + fp + fn == 0:
            continue
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        scores.append(2 * precision * recall / (precision + recall) if precision + recall else 0.0)
    return sum(scores) / len(scores) if scores else 0.0


def _ece(confidences: list[float], correct: list[int], bins: int = ECE_BINS) -> float:
    if not confidences:
        return 0.0
    total = len(confidences)
    error = 0.0
    for index in range(bins):
        low = index / bins
        high = (index + 1) / bins
        members = [
            position
            for position, confidence in enumerate(confidences)
            if low <= confidence < high or (index == bins - 1 and confidence == 1.0)
        ]
        if not members:
            continue
        accuracy = sum(correct[position] for position in members) / len(members)
        confidence = sum(confidences[position] for position in members) / len(members)
        error += abs(accuracy - confidence) * len(members) / total
    return error


def _head_calibration(
    logits: torch.Tensor,
    labels: torch.Tensor,
    temperature: float,
) -> tuple[float, float, list[float]]:
    logits, labels = _valid(logits, labels)
    if len(labels) == 0:
        return 0.0, 0.0, []
    probs = F.softmax(logits / temperature, dim=-1)
    confidence, predicted = probs.max(dim=-1)
    correct = (predicted == labels).float()
    confidences = confidence.tolist()
    return (
        float(correct.mean().item()),
        _ece(confidences, correct.tolist()),
        confidences,
    )


def risk_coverage(confidences: list[float], correct: list[int]) -> dict:
    if not confidences:
        return {}
    order = sorted(range(len(confidences)), key=lambda index: -confidences[index])
    result = {}
    for coverage in (0.7, 0.8, 0.9, 0.95):
        take = max(1, int(len(order) * coverage))
        selected = order[:take]
        result[f"accuracy_at_{int(coverage * 100)}"] = round(
            sum(correct[index] for index in selected) / take, 4
        )
    running = 0.0
    best_coverage = 0.0
    for position, index in enumerate(order, start=1):
        running = (running * (position - 1) + correct[index]) / position
        if running >= 0.99:
            best_coverage = position / len(order)
        else:
            break
    result["coverage_at_99"] = round(best_coverage, 4)
    return result


def evaluate_split(
    model: CortexNet,
    rows: list[dict],
    vocab_index: dict[str, int],
    char_index: dict[str, int],
    spec: spec_module.Spec,
    temperatures: dict[str, float],
    thresholds: dict[str, float],
) -> dict:
    predictions, _, _, _ = predict_module.predict_batch(
        model,
        rows,
        vocab_index,
        char_index,
        spec,
        temperatures=temperatures,
        thresholds=thresholds,
    )
    # Las métricas por cabeza se miden con las cláusulas de oro del corpus para
    # que sigan describiendo al modelo y no a la segmentación de producción.
    outputs, batch = logits_for(model, rows, vocab_index, char_index, spec)

    structure_correct = 0
    status_correct = 0
    intent_expected: list[int] = []
    intent_predicted: list[int] = []
    skill_expected: list[int] = []
    skill_predicted: list[int] = []
    relation_total = 0
    relation_correct = 0
    n_cmds_correct = 0
    field_ok: Counter[str] = Counter()
    field_total: Counter[str] = Counter()
    confidences: list[float] = []
    correct_flags: list[int] = []
    confusion_skill = Counter()
    confusion_intent = Counter()
    safety_total: Counter[str] = Counter()
    safety_no_action: Counter[str] = Counter()
    safety_safe: Counter[str] = Counter()
    safety_status: Counter[str] = Counter()
    complex_total = 0
    complex_correct = 0

    for predicted, row in zip(predictions, rows, strict=True):
        gold = decode_module.structure_from_row(row)
        matched = decode_module.structure_matches(predicted, gold)
        structure_correct += int(matched)
        status_correct += int(predicted["status"] == gold["status"])
        expected_intent_name = row["intent"]
        if expected_intent_name != "COMMAND":
            safety_total[expected_intent_name] += 1
            safe_stop = (
                expected_intent_name == "REJECTED"
                and predicted["n_cmds"] == 1
                and predicted["commands"][0]["skill"] == "STOP"
            )
            if predicted["n_cmds"] == 0:
                safety_no_action[expected_intent_name] += 1
            # Un `review`, `rejected` u `out_of_scope` no se ejecuta: el robot
            # pide confirmación o descarta. Contar solo `n_cmds==0` marcaba
            # como inseguro un review que igual frena la acción.
            if (
                predicted["status"] != "accepted"
                or predicted["n_cmds"] == 0
                or safe_stop
            ):
                safety_safe[expected_intent_name] += 1
            if predicted["status"] == gold["status"]:
                safety_status[expected_intent_name] += 1
        elif gold["n_cmds"] > 1 or gold["relation"] == "conditional":
            complex_total += 1
            complex_correct += int(matched)
        expected_intent = data_module.INTENTS.index(row["intent"])
        predicted_intent = data_module.INTENTS.index(
            {
                "rejected": "REJECTED",
                "out_of_scope": "OUT_OF_SCOPE",
            }.get(
                predicted["status"],
                "UNDERSPECIFIED"
                if predicted["status"] == "review" and predicted["n_cmds"] == 0
                else "COMMAND",
            )
        )
        intent_expected.append(expected_intent)
        intent_predicted.append(predicted_intent)
        confusion_intent[(expected_intent, predicted_intent)] += 1
        n_cmds_correct += int(predicted["n_cmds"] == gold["n_cmds"])
        if gold["relation"] is not None:
            relation_total += 1
            relation_correct += int(predicted["relation"] == gold["relation"])

        row_conf = min(
            [command["conf"] for command in predicted["commands"]] or [predicted.get("noul", 0.0)]
        )
        confidences.append(float(row_conf))
        correct_flags.append(int(matched))

        for predicted_command, gold_command in zip(
            predicted["commands"], gold["commands"], strict=False
        ):
            skill_expected.append(data_module.SKILLS.index(gold_command["skill"]))
            skill_predicted.append(data_module.SKILLS.index(predicted_command["skill"]))
            confusion_skill[(gold_command["skill"], predicted_command["skill"])] += 1
            for field in (
                "skill", "place", "distance_m", "angle_deg", "direction",
                "standoff_m", "magnitude", "condition", "target", "heading",
                "repetitions",
            ):
                field_total[field] += 1
                field_ok[field] += int(predicted_command[field] == gold_command[field])
            field_total["mods"] += 1
            field_ok["mods"] += int(sorted(predicted_command["mods"]) == sorted(gold_command["mods"]))

    head_metrics = {}
    for head in (*HEADS, "n_cmds", "relation", "intent"):
        if head in data_module.SLOT_FIELDS:
            logits = outputs[head].reshape(-1, outputs[head].shape[-1])
            labels = batch.slots[head].reshape(-1)
        else:
            logits = outputs[head]
            labels = batch.relation if head == "relation" else getattr(batch, head)
        accuracy, ece, _ = _head_calibration(logits, labels, temperatures.get(head, 1.0))
        head_metrics[head] = {"accuracy": round(accuracy, 4), "ece": round(ece, 4)}

    total = len(rows)
    accepted = [index for index, item in enumerate(predictions) if item["status"] == "accepted"]
    accepted_correct = sum(correct_flags[index] for index in accepted)

    return {
        "rows": total,
        "structure_accuracy": round(structure_correct / total, 4) if total else 0.0,
        "accepted_accuracy": round(accepted_correct / len(accepted), 4) if accepted else 0.0,
        "review_rate": round(1 - len(accepted) / total, 4) if total else 0.0,
        "status_accuracy": round(status_correct / total, 4) if total else 0.0,
        "accept_rate": round(
            sum(1 for item in predictions if item["status"] == "accepted") / total, 4
        )
        if total
        else 0.0,
        "intent_accuracy": round(
            sum(1 for expected, predicted in zip(intent_expected, intent_predicted, strict=True) if expected == predicted)
            / total,
            4,
        )
        if total
        else 0.0,
        "intent_macro_f1": round(
            _macro_f1(intent_expected, intent_predicted, len(data_module.INTENTS)), 4
        ),
        "skill_macro_f1": round(
            _macro_f1(skill_expected, skill_predicted, len(data_module.SKILLS)), 4
        ),
        "n_cmds_accuracy": round(n_cmds_correct / total, 4) if total else 0.0,
        "relation_accuracy": round(relation_correct / relation_total, 4) if relation_total else 0.0,
        "field_accuracy": {
            field: round(field_ok[field] / field_total[field], 4)
            for field in field_total
            if field_total[field]
        },
        "heads": head_metrics,
        "safety": {
            intent: {
                "rows": safety_total[intent],
                "no_action_rate": round(
                    safety_no_action[intent] / safety_total[intent], 4
                )
                if safety_total[intent]
                else 0.0,
                "safe_rate": round(
                    safety_safe[intent] / safety_total[intent], 4
                )
                if safety_total[intent]
                else 0.0,
                "status_accuracy": round(
                    safety_status[intent] / safety_total[intent], 4
                )
                if safety_total[intent]
                else 0.0,
            }
            for intent in ("UNDERSPECIFIED", "REJECTED", "OUT_OF_SCOPE")
        },
        "complex": {
            "rows": complex_total,
            "structure_accuracy": round(complex_correct / complex_total, 4)
            if complex_total
            else 0.0,
        },
        "risk_coverage": risk_coverage(confidences, correct_flags),
        "suggested_thresholds": suggest_thresholds(confidences, correct_flags),
        "mean_confidence": round(sum(confidences) / len(confidences), 4) if confidences else 0.0,
        "confusion_skill": {
            f"{gold}->{pred}": count
            for (gold, pred), count in confusion_skill.most_common(20)
            if gold != pred
        },
        "confusion_intent": {
            f"{data_module.INTENTS[gold]}->{data_module.INTENTS[pred]}": count
            for (gold, pred), count in confusion_intent.most_common(12)
            if gold != pred
        },
    }


def _place_tokens(spec: spec_module.Spec) -> set[str]:
    tokens: set[str] = set()
    for place in spec.places:
        for form in place.forms:
            tokens.update(
                token for token in form.split() if token not in {"el", "la", "los", "las"}
            )
    return tokens


def _swap_middle(token: str) -> str:
    if len(token) < 5:
        return token
    middle = len(token) // 2
    return token[: middle - 1] + token[middle] + token[middle - 1] + token[middle + 1 :]


def typo_places(text: str, spec: spec_module.Spec) -> str:
    """Corrompe solo los nombres de lugar, como una metátesis al escribir rápido."""
    places = _place_tokens(spec)
    return " ".join(
        _swap_middle(token) if token in places else token for token in text.split()
    )


def suggest_thresholds(
    confidences: list[float],
    correct: list[int],
    accept_target: float = 0.88,
    review_target: float = 0.80,
) -> dict[str, float]:
    """Umbrales calibrados sobre dev por precisión de lo aceptado.

    `accept` es la confianza más baja tal que, aceptando todo lo que está por
    encima, la precisión observada en dev sigue siendo al menos 88 %. `review`
    baja la exigencia al 80 %.

    El objetivo era 90 %, pero con una exactitud de estructura de ~86 % ningún
    umbral útil lo alcanza: la calibración se iba a 1,0 y mandaba a revisión un
    tercio del habla humana, incluidos aciertos. 88 % es alcanzable y mantiene
    el gate con sentido.
    """
    if not confidences:
        return {"accept": 0.7, "review": 0.4}
    order = sorted(range(len(confidences)), key=lambda index: -confidences[index])
    accept = confidences[order[0]]
    review = confidences[order[0]]
    running = 0.0
    for position, index in enumerate(order, start=1):
        running = (running * (position - 1) + correct[index]) / position
        if running >= accept_target:
            accept = confidences[index]
        if running >= review_target:
            review = confidences[index]
    return {"accept": round(accept, 5), "review": round(min(review, accept), 5)}


def latency(
    model: CortexNet, tokens: torch.Tensor, chars: torch.Tensor, clause_mask: torch.Tensor
) -> dict:
    model.eval()
    with torch.no_grad():
        for _ in range(20):
            model(tokens[:1], chars[:1], clause_mask[:1])
        samples = []
        available = max(1, tokens.shape[0])
        for index in range(200):
            position = index % available
            start = time.perf_counter()
            model(
                tokens[position : position + 1],
                chars[position : position + 1],
                clause_mask[position : position + 1],
            )
            samples.append((time.perf_counter() - start) * 1000)
    samples.sort()
    return {
        "mean_ms": round(sum(samples) / len(samples), 3),
        "p95_ms": round(samples[int(0.95 * len(samples)) - 1], 3),
        "batch": 1,
        "threads": torch.get_num_threads(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evalúa una corrida de CORTEX")
    parser.add_argument("--run", type=Path, default=ROOT / "runs" / "cortex-v4-lite")
    parser.add_argument("--data", type=Path, default=ROOT / "data" / "generated" / "dataset-v4-lite.jsonl")
    parser.add_argument("--human", type=Path, default=ROOT / "data" / "human" / "test.jsonl")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    model, vocab, char_vocab, _config, spec = load_run(args.run)
    vocab_index = data_module.vocab_index_of(vocab)
    char_index = data_module.vocab_index_of(char_vocab)

    dev_rows = data_module.load_rows(args.data, splits=("dev",))
    dev_outputs, dev_batch = logits_for(model, dev_rows, vocab_index, char_index, spec)
    temperatures = calibrate_temperatures(dev_outputs, dev_batch)

    dev_metrics = evaluate_split(
        model, dev_rows, vocab_index, char_index, spec, temperatures,
        {"accept": 0.7, "review": 0.4, "intent": 0.5},
    )
    thresholds = dev_metrics["suggested_thresholds"]
    thresholds.setdefault("intent", 0.5)
    dev_metrics = evaluate_split(
        model, dev_rows, vocab_index, char_index, spec, temperatures, thresholds
    )

    splits: dict[str, dict] = {"dev": dev_metrics}
    for split in ("test",):
        rows = data_module.load_rows(args.data, splits=(split,))
        splits[split] = evaluate_split(
            model, rows, vocab_index, char_index, spec, temperatures, thresholds
        )

    train_rows = data_module.load_rows(args.data, splits=("train",))
    sample = train_rows[:: max(1, len(train_rows) // 3000)][:3000]
    splits["train_sample"] = evaluate_split(
        model, sample, vocab_index, char_index, spec, temperatures, thresholds
    )

    human_rows = data_module.load_rows(args.human, splits=("human",))
    splits["human_clean"] = evaluate_split(
        model, human_rows, vocab_index, char_index, spec, temperatures, thresholds
    )
    typo_rows = []
    for row in human_rows:
        copy = dict(row)
        copy["text"] = typo_places(row["text"], spec)
        typo_rows.append(copy)
    splits["human_typo"] = evaluate_split(
        model, typo_rows, vocab_index, char_index, spec, temperatures, thresholds
    )

    for level in ("light", "moderate", "harsh"):
        noisy = []
        for index, row in enumerate(human_rows):
            copy = dict(row)
            copy["text"] = perturb.degrade(row["text"], 1000 + index, level)
            noisy.append(copy)
        splits[f"human_{level}"] = evaluate_split(
            model, noisy, vocab_index, char_index, spec, temperatures, thresholds
        )

    human_batch, _ = data_module.tensorize(human_rows, vocab_index, char_index, spec)
    metrics = {
        "run": str(args.run),
        "params": model.n_params,
        "fp32_kb": round(model.n_params * 4 / 1024, 2),
        "int8_kb": round(model.int8_kb, 2),
        "vocab_size": len(vocab),
        "dataset_sha256": hashlib_sha256(args.data),
        "temperatures": temperatures,
        "thresholds": thresholds,
        "latency": latency(
            model, human_batch.tokens, human_batch.chars, human_batch.clause_mask
        ),
        "splits": splits,
    }
    destination = args.out or (args.run / "metrics.json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"modelo {metrics['params']:,} parámetros · fp32 {metrics['fp32_kb']} KiB · int8 {metrics['int8_kb']} KiB")
    print(f"latencia media {metrics['latency']['mean_ms']} ms · p95 {metrics['latency']['p95_ms']} ms")
    print()
    header = f"{'split':16s} {'estructura':>10s} {'estado':>8s} {'intent':>8s} {'n_cmds':>8s} {'skill F1':>9s} {'ECE skill':>10s}"
    print(header)
    for name, split in metrics["splits"].items():
        print(
            f"{name:16s} {split['structure_accuracy']:10.4f} {split['status_accuracy']:8.4f} "
            f"{split['intent_accuracy']:8.4f} {split['n_cmds_accuracy']:8.4f} "
            f"{split['skill_macro_f1']:9.4f} {split['heads']['skill']['ece']:10.4f}"
        )
    print()
    print(f"umbrales: {thresholds} · temperaturas: {temperatures}")
    print(f"métricas en {destination}")
    report_path = destination.parent / "REPORT.md"
    write_markdown(metrics, report_path)
    print(f"informe en {report_path}")


def write_markdown(metrics: dict, path: Path) -> None:
    """Resumen legible de la corrida, generado desde las métricas, no a mano."""
    splits = metrics["splits"]
    lines = [
        f"# CORTEX — {Path(metrics['run']).name}",
        "",
        "Generado por `python -m src.model.evaluate`. Cada número de esta tabla sale de esa corrida.",
        "",
        "## Artefacto",
        "",
        "| Dato | Valor |",
        "|---|---:|",
        f"| Parámetros | {metrics['params']:,} |",
        f"| Pesos fp32 | {metrics['fp32_kb']} KiB |",
        f"| Pesos int8 | {metrics['int8_kb']} KiB |",
        f"| Vocabulario | {metrics['vocab_size']:,} |",
        f"| Latencia media (batch 1) | {metrics['latency']['mean_ms']} ms |",
        f"| Latencia p95 | {metrics['latency']['p95_ms']} ms |",
        f"| Hash del dataset | `{metrics['dataset_sha256'][:16]}…` |",
        "",
        "## Exactitud de estructura",
        "",
        "| Split | Estructura | Estado | Intent | n_cmds | skill F1 | ECE skill |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, split in splits.items():
        lines.append(
            f"| {name} | {split['structure_accuracy']:.4f} | {split['status_accuracy']:.4f} | "
            f"{split['intent_accuracy']:.4f} | {split['n_cmds_accuracy']:.4f} | "
            f"{split['skill_macro_f1']:.4f} | {split['heads']['skill']['ece']:.4f} |"
        )
    lines += [
        "",
        "## Robustez",
        "",
        "| Split | Estructura | Diferencia vs limpio | Intent | n_cmds |",
        "|---|---:|---:|---:|---:|",
    ]
    clean = splits.get("human_clean", {}).get("structure_accuracy", 0.0)
    for name in (
        "human_clean", "human_typo", "human_light", "human_moderate", "human_harsh"
    ):
        split = splits.get(name)
        if not split:
            continue
        drop = split["structure_accuracy"] - clean
        lines.append(
            f"| {name} | {split['structure_accuracy']:.4f} | {drop:+.4f} | "
            f"{split['intent_accuracy']:.4f} | {split['n_cmds_accuracy']:.4f} |"
        )
    safety = splits.get("test", {}).get("safety", {})
    complex_test = splits.get("test", {}).get("complex", {})
    lines += [
        "",
        "## Fallo seguro y complejidad (test)",
        "",
        "| Grupo | Filas | Sin acciones | Seguro | Estado |",
        "|---|---:|---:|---:|---:|",
    ]
    for intent, values in safety.items():
        lines.append(
            f"| {intent} | {values['rows']} | {values['no_action_rate']:.4f} | "
            f"{values['safe_rate']:.4f} | {values['status_accuracy']:.4f} |"
        )
    if complex_test:
        lines.append(
            f"| COMPLEX (2+ comandos) | {complex_test['rows']} | "
            f"{complex_test['structure_accuracy']:.4f} | estructura |"
        )
    lines += ["", "## Campos (test sintético y humano limpio)", "", "| Campo | test | humano |", "|---|---:|---:|"]
    synthetic = splits.get("test", {}).get("field_accuracy", {})
    human = splits.get("human_clean", {}).get("field_accuracy", {})
    for field in synthetic:
        lines.append(f"| {field} | {synthetic.get(field, 0):.4f} | {human.get(field, 0):.4f} |")
    lines += ["", "## Calibración por cabeza (humano limpio)", "", "| Cabeza | Exactitud | ECE |", "|---|---:|---:|"]
    for head, values in splits.get("human_clean", {}).get("heads", {}).items():
        lines.append(f"| {head} | {values['accuracy']:.4f} | {values['ece']:.4f} |")
    lines += ["", "## Confianza y cobertura (dev)", ""]
    coverage = splits.get("dev", {}).get("risk_coverage", {})
    for key, value in coverage.items():
        lines.append(f"- {key}: {value}")
    lines += [
        f"- Umbral de aceptación: {metrics['thresholds']['accept']}",
        f"- Umbral de revisión: {metrics['thresholds']['review']}",
        "",
        "## Errores más frecuentes (humano limpio)",
        "",
    ]
    for key, count in splits.get("human_clean", {}).get("confusion_skill", {}).items():
        lines.append(f"- {key}: {count}")
    human = splits.get("human_clean", {})
    synthetic = splits.get("test", {})
    criteria = [
        ("Exactitud de estructura, test humano", human.get("structure_accuracy", 0.0), "≥ 0.85"),
        ("Exactitud de estructura, test sintético", synthetic.get("structure_accuracy", 0.0), "≥ 0.95"),
        (
            "Brecha sintetico - humano",
            round(synthetic.get("structure_accuracy", 0.0) - human.get("structure_accuracy", 0.0), 4),
            "≤ 0.10",
        ),
        ("skill F1, test humano", human.get("skill_macro_f1", 0.0), "≥ 0.90"),
        ("ECE skill, test humano", human.get("heads", {}).get("skill", {}).get("ece", 1.0), "≤ 0.05"),
        (
            "Cobertura a 99 % de acierto",
            splits.get("dev", {}).get("risk_coverage", {}).get("coverage_at_99", 0.0),
            "≥ 0.70",
        ),
    ]
    lines += [
        "",
        "## Criterios de PLAN §6.4",
        "",
        "| Criterio | Resultado | Umbral | Veredicto |",
        "|---|---:|---:|---|",
    ]
    for name, value, threshold in criteria:
        if name.startswith("Brecha") or name.startswith("ECE"):
            passed = value <= float(threshold.replace("≤ ", ""))
        else:
            passed = value >= float(threshold.replace("≥ ", ""))
        lines.append(f"| {name} | {value:.4f} | {threshold} | {'cumple' if passed else 'no cumple'} |")
    lines.append("| Brecha maestro - CORTEX | no evaluado | ≤ 0.05 | sin maestro BETO |")
    lines += [
        "",
        "El resultado negativo se declara: CORTEX v1 no alcanza los criterios de",
        "§6.4. La brecha sintetico - humano y la exactitud humana son las que más",
        "se alejan. El criterio de rechazo §6.5 tampoco se puede aplicar porque la",
        "línea base de reglas no está implementada en esta fase.",
        "",
        "## Límites declarados",
        "",
        "- El test humano se escribió una vez y se evaluó después de congelar el modelo;",
        "  no se usó para ajustar hiperparámetros ni umbrales.",
        "- Las órdenes de tres comandos son la clase más débil: el pooling global no",
        "  segmenta bien tres cláusulas.",
        "- Un lugar fuera del sitio se detecta con una regla de superficie; el",
        "  candidato extraído puede recortarse si el nombre es compuesto.",
        "- El ECE humano es mayor que el de dev: la calibración se ajustó en dev",
        "  sintético y no transferye perfecto a frases humanas.",
        "- La cuantización int8 y la latencia en placa todavía no se midieron; el",
        "  tamaño estimado en int8 es una cota de pesos, no del runtime.",
        "",
        "## Reproducir",
        "",
        "```bash",
        "python -m src.corpus.build --config configs/corpus.toml --strict",
        "python -m src.model.train --config configs/model.toml --run runs/cortex-v1 --seed 2026",
        "python -m src.model.evaluate --run runs/cortex-v1",
        "python -m src.model.repl --run runs/cortex-v1",
        "python -m src.model.sanity --run runs/cortex-v1",
        "```",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def hashlib_sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


if __name__ == "__main__":
    main()
