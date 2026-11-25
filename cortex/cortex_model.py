"""CORTEX — API pública de inferencia.

Entra texto crudo en español, sale el JSON del contrato (`contract/contract.json`).
El robot (ARV) resuelve los nombres de lugar a poses; CORTEX no conoce el mapa.

Uso como biblioteca:

    from cortex_model import Cortex

    cortex = Cortex(site_path="configs/site.json")
    resultado = cortex.parse("ve a la cocina despacio")

Uso desde la terminal:

    python cortex_model.py "ve a la cocina despacio"
    echo "gira 90 grados a la izquierda" | python cortex_model.py

El modelo está congelado en `runs/cortex-v4-lite`: 330 431 parámetros y una
CNN cuantizable. No requiere GPU.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from model import data as data_module  # noqa: E402
from model import predict as predict_module  # noqa: E402
from model import site as site_module  # noqa: E402

DEFAULT_RUN = ROOT / "runs" / "cortex-v4-lite"
DEFAULT_SITE = ROOT / "configs" / "site.json"

__all__ = ["DEFAULT_RUN", "DEFAULT_SITE", "Cortex", "main"]


class Cortex:
    """Modelo congelado + sitio del robot, listo para responder frases."""

    def __init__(
        self,
        run_dir: str | Path | None = None,
        site_path: str | Path | None = None,
        *,
        threads: int | None = None,
    ) -> None:
        self.run_dir = Path(run_dir) if run_dir is not None else DEFAULT_RUN
        self.site_path = site_module.configure(
            site_path if site_path is not None else DEFAULT_SITE
        )

        if threads is not None:
            import torch

            torch.set_num_threads(threads)

        (
            self.model,
            vocab,
            char_vocab,
            self.model_config,
            self.spec,
        ) = predict_module.load_run(self.run_dir)
        self.vocab_index = data_module.vocab_index_of(vocab)
        self.char_index = data_module.vocab_index_of(char_vocab)

        metrics_path = self.run_dir / "metrics.json"
        metrics = (
            json.loads(metrics_path.read_text(encoding="utf-8"))
            if metrics_path.exists()
            else {}
        )
        self.temperatures: dict[str, float] = metrics.get("temperatures", {})
        self.thresholds: dict[str, float] = metrics.get(
            "thresholds", {"accept": 0.70, "review": 0.40, "intent": 0.50}
        )
        self.metrics = metrics

    def parse(
        self,
        text: str,
        prev: str | None = None,
        *,
        with_latency: bool = False,
    ) -> dict[str, Any]:
        """Convierte una frase en el JSON del contrato.

        `prev` es el turno anterior para resolver elipsis («y después volvé»).
        `with_latency` agrega `_latency_ms`, que no forma parte del contrato.
        """
        started = time.perf_counter()
        result = predict_module.predict_one(
            self.model,
            text,
            prev,
            self.vocab_index,
            self.char_index,
            self.spec,
            temperatures=self.temperatures,
            thresholds=self.thresholds,
        )
        if with_latency:
            result["_latency_ms"] = round((time.perf_counter() - started) * 1000, 3)
        else:
            result.pop("_latency_ms", None)
        return result

    def __call__(self, text: str, prev: str | None = None) -> dict[str, Any]:
        return self.parse(text, prev)

    def __repr__(self) -> str:
        return (
            f"Cortex(run={self.run_dir.name!r}, "
            f"params={self.model.n_params:,}, site={str(self.site_path)!r})"
        )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="CORTEX: texto en español → JSON del contrato"
    )
    parser.add_argument(
        "text",
        nargs="*",
        help="frase(s) a interpretar; si se omite, lee una por línea de stdin",
    )
    parser.add_argument("--run", type=Path, default=DEFAULT_RUN)
    parser.add_argument("--site", type=Path, default=DEFAULT_SITE)
    parser.add_argument("--prev", default=None, help="turno anterior para elipsis")
    parser.add_argument("--latency", action="store_true", help="agrega _latency_ms")
    parser.add_argument("--threads", type=int, default=None)
    args = parser.parse_args(argv)

    cortex = Cortex(args.run, args.site, threads=args.threads)
    phrases = args.text or [line.strip() for line in sys.stdin if line.strip()]
    for phrase in phrases:
        result = cortex.parse(phrase, prev=args.prev, with_latency=args.latency)
        print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
