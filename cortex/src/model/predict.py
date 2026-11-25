"""Ruta única de inferencia: texto crudo → JSON del contrato.

Antes de este módulo había dos caminos distintos: la consola (`repl.py`)
preprocesaba y quitaba las condiciones antes de codificar, y la evaluación
(`evaluate.py`) codificaba las cláusulas crudas del corpus. El mismo texto podía
dar dos salidas diferentes y el número reportado no describía lo que ARV iba a
llamar.

Todo lo que infiere pasa por acá. `prepare` decide una sola vez qué texto ve el
modelo y qué cláusulas ve el decode; `predict_batch` es la forma batcheada que
usa la evaluación y `predict_one` la forma de una frase que usa la consola. Las
dos comparten `prepare`, así que no pueden divergir.

La segmentación de producción es `split_command_clauses`: parte la frase y
descarta las cláusulas que son solo condición, porque el corpus entrena con una
cláusula por comando y la condición va dentro de la cláusula del comando. Las
cláusulas de oro del corpus se pueden pasar con `gold_clauses=True` solo como
diagnóstico; no es la ruta que se reporta.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import torch

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from corpus import spec as spec_module  # noqa: E402
from model import data as data_module  # noqa: E402
from model import decode as decode_module  # noqa: E402
from model.nets import CortexNet  # noqa: E402
from model.preprocess import preprocess_text  # noqa: E402

__all__ = [
    "load_run",
    "predict_batch",
    "predict_one",
    "prepare",
    "prepare_row",
]


def load_run(
    run_dir: Path,
) -> tuple[CortexNet, list[str], list[str], dict, spec_module.Spec]:
    """Carga una corrida congelada sin depender de `evaluate`."""
    spec = spec_module.load()
    data_module.set_places(spec)
    vocab = data_module.load_vocab(run_dir / "vocab.json")
    char_vocab = data_module.load_vocab(run_dir / "char_vocab.json")
    config = json.loads((run_dir / "model_config.json").read_text(encoding="utf-8"))
    model = CortexNet(**config)
    model.load_state_dict(torch.load(run_dir / "model.pt", map_location="cpu"))
    model.eval()
    return model, vocab, char_vocab, config, spec


def prepare(
    text: str,
    prev: str | None,
    spec: spec_module.Spec,
    clauses: list[str] | None = None,
) -> tuple[str, str | None, list[str]]:
    """Forma canónica que comparten la consola y la evaluación.

    Devuelve el texto preprocesado, el turno anterior preprocesado y las
    cláusulas de comando. Si `clauses` viene del corpus se usa como segmentación
    de oro (diagnóstico); si no, se segmenta con la ruta de producción.
    """
    text = preprocess_text(text, spec)
    if prev is not None:
        prev = preprocess_text(prev, spec)
    if clauses is None:
        clauses = decode_module.split_command_clauses(text, spec)
    else:
        clauses = [
            preprocess_text(clause, spec)
            for clause in clauses
            if clause and clause.strip()
        ]
        if not clauses:
            clauses = decode_module.split_command_clauses(text, spec)
    if not clauses:
        clauses = [text]
    return text, prev, clauses


def prepare_row(
    row: dict,
    spec: spec_module.Spec,
    *,
    gold_clauses: bool = False,
) -> dict:
    """Fila lista para `encode_row` y para `decode_sample`.

    Conserva las claves originales (etiquetas, split) para que `tensorize` pueda
    calcular las etiquetas del lote sin mezclarlas con la segmentación de
    producción.
    """
    clauses = row.get("clauses") if gold_clauses else None
    text, prev, prepared_clauses = prepare(
        row["text"], row.get("prev"), spec, clauses=clauses
    )
    return {**row, "text": text, "prev": prev, "clauses": prepared_clauses}


def predict_batch(
    model: CortexNet,
    rows: list[dict],
    vocab_index: dict[str, int],
    char_index: dict[str, int],
    spec: spec_module.Spec,
    *,
    temperatures: dict[str, float],
    thresholds: dict[str, float],
    gold_clauses: bool = False,
    batch_size: int = 512,
) -> tuple[list[dict], dict[str, torch.Tensor], Any, float]:
    """Infiere un lote completo por la misma ruta que la consola.

    Devuelve las predicciones, los logits, el `Batch` de etiquetas y el tiempo
    del forward en milisegundos.
    """
    prepared = [prepare_row(row, spec, gold_clauses=gold_clauses) for row in rows]
    batch, _ = data_module.tensorize(
        prepared, vocab_index, char_index, spec, label_rows=rows
    )

    outputs: dict[str, list[torch.Tensor]] = {}
    started = time.perf_counter()
    with torch.no_grad():
        for start in range(0, len(prepared), batch_size):
            chunk = model(
                batch.tokens[start : start + batch_size],
                batch.chars[start : start + batch_size],
                batch.clause_mask[start : start + batch_size],
            )
            for key, value in chunk.items():
                outputs.setdefault(key, []).append(value)
    forward_ms = (time.perf_counter() - started) * 1000
    logits = {key: torch.cat(values, dim=0) for key, values in outputs.items()}

    results: list[dict] = []
    for position, row in enumerate(prepared):
        sample = {key: value[position] for key, value in logits.items()}
        results.append(
            decode_module.decode_sample(
                sample,
                row["text"],
                spec,
                temperatures=temperatures,
                accept_threshold=thresholds["accept"],
                review_threshold=thresholds["review"],
                intent_threshold=thresholds.get("intent", 0.5),
                prev=row["prev"],
                clauses=row["clauses"],
            )
        )
    return results, logits, batch, forward_ms


def predict_one(
    model: CortexNet,
    text: str,
    prev: str | None,
    vocab_index: dict[str, int],
    char_index: dict[str, int],
    spec: spec_module.Spec,
    *,
    temperatures: dict[str, float],
    thresholds: dict[str, float],
) -> dict:
    """Infiere una frase y adjunta la latencia del forward."""
    row = {
        "text": text,
        "prev": prev,
        "intent": "COMMAND",
        "structure": {"n_cmds": 1, "relation": None, "commands": []},
    }
    results, _, _, forward_ms = predict_batch(
        model,
        [row],
        vocab_index,
        char_index,
        spec,
        temperatures=temperatures,
        thresholds=thresholds,
    )
    result = results[0]
    result["_latency_ms"] = round(forward_ms, 3)
    return result
