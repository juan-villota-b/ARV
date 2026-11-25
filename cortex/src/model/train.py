"""Entrenamiento reproducible de la CNN de CORTEX en CPU.

Todo el estado que hace reproducible un número queda guardado en la corrida:
semilla, configuración, vocabulario y hash del dataset. Sin eso, la métrica no
existe.

El bucle es deliberadamente simple. Los tensores se pre-tokenizan una vez y el
lote se arma por indexación: con 70 000 filas y ventanas de 32 tokens, un
`DataLoader` conworkers cuesta más de lo que aporta.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
import tomllib
from pathlib import Path

import torch
from torch.nn import functional as F

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from corpus import spec as spec_module  # noqa: E402
from model import data as data_module  # noqa: E402
from model import decode as decode_module  # noqa: E402
from model.nets import CortexNet  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]

DEFAULT_TRAIN = {
    "batch_size": 256,
    "epochs": 14,
    "lr": 0.002,
    "weight_decay": 0.01,
    "warmup": 0.08,
    "patience": 4,
    "threads": 12,
}

# Pesos de la pérdida. Se declaran y se reportan; no se ajustan a ciegas.
LOSS_WEIGHTS = {
    "skill": 1.0,
    "place": 1.0,
    "place2": 0.6,
    "place3": 0.4,
    "mods": 0.8,
    "condition": 0.5,
    "magnitude": 0.5,
    "distance": 0.8,
    "angle": 0.8,
    "direction": 0.4,
    "standoff": 0.5,
    "target": 0.3,
    "heading": 0.3,
    "repetitions": 0.5,
    "n_cmds": 1.0,
    "relation": 0.6,
    "intent": 1.0,
}


def dataset_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _balanced_weights(labels: torch.Tensor, n_classes: int) -> torch.Tensor:
    counts = torch.bincount(labels[labels >= 0].reshape(-1), minlength=n_classes).float()
    weights = counts.sum() / (counts.clamp(min=1.0) * n_classes)
    return weights.clamp(max=5.0)


def compute_loss(
    out: dict[str, torch.Tensor],
    batch: data_module.Batch,
    class_weights: dict[str, torch.Tensor],
) -> tuple[torch.Tensor, dict[str, float]]:
    parts: dict[str, float] = {}
    total = torch.zeros((), dtype=torch.float32, device=out["intent"].device)

    def masked_ce(logits: torch.Tensor, labels: torch.Tensor, weight: torch.Tensor | None) -> torch.Tensor:
        """Cross-entropy sobre las posiciones válidas.

        Si un lote no tiene ninguna etiqueta válida para una cabeza (por ejemplo
        `place2` cuando ningún PATROL lleva dos lugares), la media sobre cero
        elementos sería NaN y envenenaría toda la pérdida. En ese caso la cabeza
        no aporta y se devuelve cero.
        """
        mask = labels != data_module.IGNORE
        if not bool(mask.any()):
            return torch.zeros((), dtype=logits.dtype, device=logits.device)
        return F.cross_entropy(logits[mask], labels[mask], weight=weight)

    for field in data_module.SLOT_FIELDS:
        logits = out[field].reshape(-1, out[field].shape[-1])
        labels = batch.slots[field].reshape(-1)
        loss = masked_ce(logits, labels, class_weights.get(field))
        total = total + LOSS_WEIGHTS[field] * loss
        parts[field] = float(loss.item())

    mods_loss = F.binary_cross_entropy_with_logits(out["mods"], batch.mods, reduction="none")
    mods_loss = (mods_loss * batch.mods_mask.unsqueeze(-1)).sum() / batch.mods_mask.sum().clamp(min=1.0)
    total = total + LOSS_WEIGHTS["mods"] * mods_loss
    parts["mods"] = float(mods_loss.item())

    for field, weight in (
        ("n_cmds", LOSS_WEIGHTS["n_cmds"]),
        ("intent", LOSS_WEIGHTS["intent"]),
        ("relation", LOSS_WEIGHTS["relation"]),
    ):
        labels = batch.relation if field == "relation" else getattr(batch, field)
        loss = masked_ce(out[field], labels, class_weights.get(field))
        total = total + weight * loss
        parts[field] = float(loss.item())

    return total, parts


@torch.no_grad()
def predict_structure_accuracy(
    model: CortexNet,
    batch: data_module.Batch,
    rows: list[dict],
    spec: spec_module.Spec,
    batch_size: int = 512,
    device: torch.device | None = None,
) -> tuple[float, int, list[dict]]:
    device = device or torch.device("cpu")
    model.eval()
    predictions: list[dict] = []
    for start in range(0, len(rows), batch_size):
        chunk = batch.tokens[start : start + batch_size].to(device)
        chars = batch.chars[start : start + batch_size].to(device)
        clause_mask = batch.clause_mask[start : start + batch_size].to(device)
        out = model(chunk, chars, clause_mask)
        for position, row in enumerate(rows[start : start + batch_size]):
            # El decode es determinista y vive en CPU; solo el forward usa GPU.
            sample = {key: value[position].cpu() for key, value in out.items()}
            clauses = row.get("clauses") or decode_module.split_clauses(row["text"], spec)
            predictions.append(
                decode_module.decode_sample(
                    sample, row["text"], spec, clauses=clauses, prev=row.get("prev")
                )
            )

    correct = 0
    for predicted, row in zip(predictions, rows, strict=True):
        gold = decode_module.structure_from_row(row)
        if decode_module.structure_matches(predicted, gold):
            correct += 1
    return correct / len(rows) if rows else 0.0, correct, predictions


def build_model(vocab_size: int, char_vocab_size: int, config: dict) -> CortexNet:
    model_config = config.get("model", {})
    # Las cabezas se dimensionan desde las tablas de datos, no desde defaults
    # duplicados en la red: agregar una repetición o un valor no puede dejar la
    # cabeza con una clase de menos.
    return CortexNet(
        vocab_size=vocab_size,
        char_vocab_size=char_vocab_size,
        n_places=len(data_module.place_names()) if data_module.place_names() else 10,
        n_mods=len(data_module.MODS),
        n_conditions=len(data_module.CONDITIONS),
        n_magnitudes=len(data_module.MAGNITUDES),
        n_distances=len(data_module.DISTANCES),
        n_angles=len(data_module.ANGLES),
        n_standoffs=len(data_module.STANDOFFS),
        n_targets=len(data_module.TARGETS),
        n_headings=len(data_module.HEADINGS),
        n_repetitions=len(data_module.REPETITIONS),
        n_cmds_classes=4,
        n_relations=len(data_module.RELATIONS),
        n_intents=len(data_module.INTENTS),
        **model_config,
    )


def train(
    config: dict,
    run_dir: Path,
    dataset_path: Path,
    seed: int,
    corpus_config: dict,
    device_name: str = "auto",
) -> dict:
    torch.manual_seed(seed)
    random.seed(seed)
    if device_name == "cuda" and not torch.cuda.is_available():
        raise SystemExit("CUDA no disponible; usá --device cpu")
    device = torch.device(
        "cuda"
        if device_name == "cuda"
        or (device_name == "auto" and torch.cuda.is_available())
        else "cpu"
    )
    if device.type == "cpu":
        torch.set_num_threads(int(config.get("threads", 12)))
    else:
        # Reproducibilidad en GPU; Kaggle no necesita el benchmark de cuDNN.
        torch.backends.cudnn.deterministic = True
        torch.backends.cudnn.benchmark = False
        torch.cuda.manual_seed_all(seed)

    spec = spec_module.load()
    data_module.set_places(spec)

    train_rows = data_module.load_rows(dataset_path, splits=("train",))
    dev_rows = data_module.load_rows(dataset_path, splits=("dev",))
    if not train_rows or not dev_rows:
        raise SystemExit("el dataset no tiene filas de train o dev")

    vocab = data_module.build_vocab(train_rows, spec)
    char_vocab = data_module.build_char_vocab(train_rows)
    vocab_index = data_module.vocab_index_of(vocab)
    char_index = data_module.vocab_index_of(char_vocab)
    train_batch, _ = data_module.tensorize(train_rows, vocab_index, char_index, spec)
    dev_batch, _ = data_module.tensorize(dev_rows, vocab_index, char_index, spec)

    model = build_model(len(vocab), len(char_vocab), config).to(device)
    # Los artefactos se guardan antes del bucle: si la corrida se interrumpe, el
    # mejor checkpoint sigue siendo evaluable y reproducible.
    data_module.save_vocab(vocab, run_dir / "vocab.json")
    data_module.save_vocab(char_vocab, run_dir / "char_vocab.json")
    (run_dir / "model_config.json").write_text(
        json.dumps(model.to_config(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (run_dir / "train_config.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=float(config.get("lr", 0.002)),
        weight_decay=float(config.get("weight_decay", 0.01)),
    )

    epochs = int(config.get("epochs", 14))
    steps_per_epoch = (len(train_rows) + int(config["batch_size"]) - 1) // int(config["batch_size"])
    total_steps = epochs * steps_per_epoch
    warmup_steps = max(1, int(total_steps * float(config.get("warmup", 0.08))))

    def learning_rate(step: int) -> float:
        base = float(config.get("lr", 0.002))
        if step < warmup_steps:
            return base * step / warmup_steps
        progress = (step - warmup_steps) / max(1, total_steps - warmup_steps)
        return base * 0.5 * (1.0 + torch.cos(torch.tensor(progress * 3.141592653589793)).item())

    class_weights = {
        "skill": _balanced_weights(train_batch.slots["skill"], len(data_module.SKILLS)),
        "n_cmds": _balanced_weights(train_batch.n_cmds, 4),
        "intent": _balanced_weights(train_batch.intent, len(data_module.INTENTS)),
        "relation": _balanced_weights(train_batch.relation, len(data_module.RELATIONS)),
    }
    class_weights = {
        key: value.to(device) for key, value in class_weights.items()
    }

    sampling_weights = torch.ones(len(train_rows), dtype=torch.float32)
    for position, row in enumerate(train_rows):
        if row["source"] == "ellipsis":
            sampling_weights[position] = 3.0
        elif row["intent"] != "COMMAND":
            sampling_weights[position] = 1.5
        else:
            sampling_weights[position] = {1: 1.0, 2: 1.3, 3: 4.0}.get(
                int(row["structure"]["n_cmds"]), 1.0
            )

    history: list[dict] = []
    best_accuracy = -1.0
    best_epoch = -1
    patience = int(config.get("patience", 4))
    step = 0
    started = time.time()

    for epoch in range(epochs):
        model.train()
        order = torch.multinomial(sampling_weights, len(train_rows), replacement=True)
        epoch_loss = 0.0
        parts_accumulator: dict[str, float] = {}

        for start in range(0, len(order), int(config["batch_size"])):
            indices = order[start : start + int(config["batch_size"])]
            tokens = train_batch.tokens[indices].to(device, non_blocking=True)
            batch = data_module.Batch(
                tokens=tokens,
                chars=train_batch.chars[indices].to(device, non_blocking=True),
                clause_mask=train_batch.clause_mask[indices].to(device, non_blocking=True),
                intent=train_batch.intent[indices].to(device, non_blocking=True),
                n_cmds=train_batch.n_cmds[indices].to(device, non_blocking=True),
                relation=train_batch.relation[indices].to(device, non_blocking=True),
                slots={
                    key: value[indices].to(device, non_blocking=True)
                    for key, value in train_batch.slots.items()
                },
                mods=train_batch.mods[indices].to(device, non_blocking=True),
                mods_mask=train_batch.mods_mask[indices].to(device, non_blocking=True),
            )
            for group in optimizer.param_groups:
                group["lr"] = learning_rate(step)
            optimizer.zero_grad(set_to_none=True)
            out = model(batch.tokens, batch.chars, batch.clause_mask)
            loss, parts = compute_loss(out, batch, class_weights)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            step += 1
            epoch_loss += float(loss.item())
            for key, value in parts.items():
                parts_accumulator[key] = parts_accumulator.get(key, 0.0) + value

        accuracy, correct, _ = predict_structure_accuracy(
            model, dev_batch, dev_rows, spec, device=device
        )
        epoch_record = {
            "epoch": epoch,
            "loss": round(epoch_loss / max(1, steps_per_epoch), 4),
            "dev_structure_accuracy": round(accuracy, 4),
            "dev_correct": correct,
            "seconds": round(time.time() - started, 1),
            "parts": {
                key: round(value / max(1, steps_per_epoch), 4)
                for key, value in parts_accumulator.items()
            },
        }
        history.append(epoch_record)
        print(
            f"época {epoch:02d}  pérdida {epoch_record['loss']:.4f}  "
            f"dev estructura {accuracy:.4f}  ({correct}/{len(dev_rows)})  "
            f"{epoch_record['seconds']}s",
            flush=True,
        )

        if accuracy > best_accuracy:
            best_accuracy = accuracy
            best_epoch = epoch
            torch.save(model.state_dict(), run_dir / "model.pt")
        elif epoch - best_epoch >= patience:
            print(f"parada temprana en la época {epoch}", flush=True)
            break

    model.load_state_dict(torch.load(run_dir / "model.pt", map_location=device))
    data_module.save_vocab(vocab, run_dir / "vocab.json")
    data_module.save_vocab(char_vocab, run_dir / "char_vocab.json")
    (run_dir / "model_config.json").write_text(
        json.dumps(model.to_config(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (run_dir / "train_config.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    summary = {
        "seed": seed,
        "dataset": str(dataset_path),
        "dataset_sha256": dataset_hash(dataset_path),
        "dataset_rows": len(train_rows) + len(dev_rows),
        "train_rows": len(train_rows),
        "dev_rows": len(dev_rows),
        "vocab_size": len(vocab),
        "char_vocab_size": len(char_vocab),
        "params": model.n_params,
        "int8_kb": round(model.int8_kb, 2),
        "best_epoch": best_epoch,
        "best_dev_structure_accuracy": round(best_accuracy, 4),
        "device": str(device),
        "history": history,
        "loss_weights": LOSS_WEIGHTS,
        "corpus_config": corpus_config,
    }
    (run_dir / "train_report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Entrena la CNN de CORTEX")
    parser.add_argument("--config", type=Path, default=ROOT / "configs" / "model-lite.toml")
    parser.add_argument("--corpus-config", type=Path, default=ROOT / "configs" / "corpus-lite.toml")
    parser.add_argument("--data", type=Path, default=ROOT / "data" / "generated" / "dataset-v4-lite.jsonl")
    parser.add_argument("--run", type=Path, default=ROOT / "runs" / "cortex-v4-lite")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument(
        "--device", choices=("auto", "cpu", "cuda"), default="auto"
    )
    args = parser.parse_args()

    config = dict(DEFAULT_TRAIN)
    if args.config.exists():
        loaded = tomllib.loads(args.config.read_text(encoding="utf-8"))
        config.update(loaded.get("train", {}))
        config["model"] = loaded.get("model", {})

    corpus_config = {}
    if args.corpus_config.exists():
        corpus_config = tomllib.loads(args.corpus_config.read_text(encoding="utf-8"))

    args.run.mkdir(parents=True, exist_ok=True)
    summary = train(
        config, args.run, args.data, args.seed, corpus_config, args.device
    )
    print(f"mejor época {summary['best_epoch']} · dev {summary['best_dev_structure_accuracy']:.4f}")
    print(f"parámetros {summary['params']:,} · int8 {summary['int8_kb']} KiB")
    print(f"corrida en {args.run}")


if __name__ == "__main__":
    main()
