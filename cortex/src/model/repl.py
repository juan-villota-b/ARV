"""Consola interactiva: escribís una frase y devuelve el JSON del contrato.

Es el entregable que se puede probar sin entrenar nada. Carga una corrida
congelada (pesos, vocabulario, umbrales y temperaturas) y no modifica nada.

La inferencia pasa por `model.predict`: la consola no preprocesa, no segmenta y
no decodifica por su cuenta. Si lo hiciera, el número reportado y el de la
consola podrían divergir, que es exactamente el bug que se corrigió en v4.

Comandos de la consola:

    /prev <frase>   fija el turno anterior para resolver elipsis
    /noise <nivel>  corrompe la entrada como un ASR: light, moderate, harsh o off
    /metrics        muestra las métricas de la corrida
    /quit           sale
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from corpus import perturb  # noqa: E402
from model import data as data_module  # noqa: E402
from model import predict as predict_module  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def load_run(run_dir: Path):
    model, vocab, char_vocab, _config, spec = predict_module.load_run(run_dir)
    vocab_index = data_module.vocab_index_of(vocab)
    char_index = data_module.vocab_index_of(char_vocab)
    metrics = {}
    metrics_path = run_dir / "metrics.json"
    if metrics_path.exists():
        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    thresholds = metrics.get("thresholds", {"accept": 0.70, "review": 0.40})
    temperatures = metrics.get("temperatures", {})
    return model, vocab_index, char_index, spec, thresholds, temperatures, metrics


def answer(
    model,
    text: str,
    prev: str | None,
    vocab_index: dict[str, int],
    char_index: dict[str, int],
    spec,
    thresholds: dict,
    temperatures: dict,
) -> dict:
    return predict_module.predict_one(
        model,
        text,
        prev,
        vocab_index,
        char_index,
        spec,
        temperatures=temperatures,
        thresholds=thresholds,
    )


def banner(metrics: dict) -> str:
    if not metrics:
        return "CORTEX 1.1.0 — sin métricas registradas"
    human = metrics["splits"].get("human_clean", {})
    synthetic = metrics["splits"].get("test", {})
    noisy = metrics["splits"].get("human_moderate", {})
    return (
        "CORTEX 1.1.0\n"
        f"  estructura: sintético {synthetic.get('structure_accuracy', 0):.3f} · "
        f"humano {human.get('structure_accuracy', 0):.3f} · "
        f"humano ruidoso {noisy.get('structure_accuracy', 0):.3f}\n"
        f"  parámetros: {metrics.get('params', 0):,} · int8 {metrics.get('int8_kb', 0)} KiB · "
        f"latencia {metrics.get('latency', {}).get('mean_ms', 0)} ms\n"
        "  escribí una frase, o /quit para salir"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Consola de CORTEX")
    parser.add_argument("--run", type=Path, default=ROOT / "runs" / "cortex-v4-lite")
    parser.add_argument("--text", help="una sola frase, sin consola interactiva")
    parser.add_argument("--prev", default=None)
    args = parser.parse_args()

    model, vocab_index, char_index, spec, thresholds, temperatures, metrics = load_run(args.run)

    if args.text:
        result = answer(
            model, args.text, args.prev, vocab_index, char_index, spec, thresholds, temperatures
        )
        latency = result.pop("_latency_ms", 0.0)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print(f"# latencia: {latency} ms")
        return

    print(banner(metrics))
    prev: str | None = args.prev
    level = "off"
    while True:
        try:
            line = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line in {"/quit", "/exit"}:
            break
        if line == "/metrics":
            print(json.dumps(metrics.get("splits", {}), ensure_ascii=False, indent=2, default=str))
            continue
        if line.startswith("/prev"):
            prev = line[5:].strip() or None
            print(f"turno anterior: {prev!r}")
            continue
        if line.startswith("/noise"):
            level = line[6:].strip() or "off"
            print(f"ruido de entrada: {level}")
            continue

        text = line
        if level != "off":
            text = perturb.degrade(line, seed=len(line), level=level)
            print(f"  (entrada corrompida: {text})")
        result = answer(
            model, text, prev, vocab_index, char_index, spec, thresholds, temperatures
        )
        latency = result.pop("_latency_ms", 0.0)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print(f"# latencia: {latency} ms")


if __name__ == "__main__":
    main()
