"""Cotización de cordura del modelo: tamaño, latencia y formas estáticas.

No es una puerta de optimización: es el límite que evita diseñar algo que después
no entre en la placa. El objetivo es un ESP32-S3 con 8 MB de PSRAM y 16 MB de
flash; el modelo vive en Python hasta que el pipeline esté congelado.

Uso: python -m src.model.sanity --run runs/cortex-v1
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import torch

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from model import evaluate as evaluate_module  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
RAM_LIMIT_KB = 8 * 1024
LATENCY_LIMIT_MS = 1000.0


def main() -> None:
    parser = argparse.ArgumentParser(description="Cordura del modelo")
    parser.add_argument("--run", type=Path, default=ROOT / "runs" / "cortex-v4-lite")
    args = parser.parse_args()

    model, vocab, char_vocab, _config, _spec = evaluate_module.load_run(args.run)
    model.eval()

    tokens = torch.zeros((1, 3, 32), dtype=torch.long)
    chars = torch.zeros((1, 3, 32, 16), dtype=torch.long)
    clause_mask = torch.ones((1, 3), dtype=torch.float32)
    with torch.no_grad():
        output = model(tokens, chars, clause_mask)

    # Arena: el pico de activaciones de una muestra. Cada conv guarda
    # [32, canales] float32; se suman las tres etapas y el pooling.
    arena_bytes = 3 * 32 * (model.emb_dim + model.char_dim) * 4
    arena_bytes += 3 * 32 * 16 * model.char_emb * 4
    width_in = model.emb_dim + model.char_dim
    for width in model.channels:
        arena_bytes += 3 * 32 * max(width, width_in) * 4
        width_in = width
    arena_bytes += 3 * model.pooled_dim * 4

    weights_fp32 = model.n_params * 4
    int8 = model.n_params
    total_kb = (weights_fp32 + arena_bytes) / 1024
    int8_total_kb = (int8 + arena_bytes) / 1024

    latency = evaluate_module.latency(model, tokens, chars, clause_mask)

    print(f"corrida:        {args.run}")
    print(f"parámetros:     {model.n_params:,}")
    print(f"vocabulario:    {len(vocab):,} palabras · {len(char_vocab):,} caracteres")
    print(f"pesos fp32:     {weights_fp32 / 1024:,.1f} KiB")
    print(f"arena estimada: {arena_bytes / 1024:,.1f} KiB")
    print(f"total fp32:     {total_kb:,.1f} KiB")
    print(f"total int8:     {int8_total_kb:,.1f} KiB")
    print(f"latencia:       media {latency['mean_ms']} ms · p95 {latency['p95_ms']} ms (batch 1)")
    print("formas:")
    for key, value in output.items():
        print(f"  {key:12s} {tuple(value.shape)}")

    problems = []
    if int8_total_kb > RAM_LIMIT_KB:
        problems.append(f"RAM int8 {int8_total_kb:.0f} KiB > {RAM_LIMIT_KB} KiB")
    if latency["mean_ms"] > LATENCY_LIMIT_MS:
        problems.append(f"latencia {latency['mean_ms']} ms > {LATENCY_LIMIT_MS} ms")
    if any(value.requires_grad for value in output.values()):
        problems.append("la salida conserva grafo")

    if problems:
        print("VEREDICTO: BLOQUEADO")
        for problem in problems:
            print(f"  - {problem}")
        raise SystemExit(1)
    print("VEREDICTO: APROBADO (límites de cordura, no de optimización)")


if __name__ == "__main__":
    main()
