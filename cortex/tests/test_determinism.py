"""El preprocesamiento no puede depender del hash de la corrida.

`_correct_token` recorre un set de objetivos y rompía empates según el orden de
iteración. Con `PYTHONHASHSEED` distinto, cinco filas del test cambiaban de
salida. Este test corre el preprocesamiento en dos procesos con semillas de hash
distintas y exige la misma cadena.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PHRASES = [
    "rota hatsa hall digamos cuidado o eh ve estudio otra vez",
    "este acerquese a la entrada a un metor de distanca o va no vaya al cuarto este de herramientas o vol no voltee hasta acanzar el digamos patio",
    "eh detengase un moento bueno y a continuacion bueno voltee hasta llegar eh comedor prinipal con precauzion y a continuacon avanze cinco metros de frente rapidamente",
    "sigue luego ve hacia este el comedor princi no principal con atencion luego ca hatsa que veas algo con atencion",
    "muevee par muevee par atras medio mtro digamos de nueov o camina hasta el bueno hay mirando bien",
    "si puedes, ve a la oficina",
    "date la vuelta",
    "avanzá metro y medio",
]

SCRIPT = (
    "import sys; sys.path.insert(0, 'src');"
    "from corpus import spec;"
    "from model.preprocess import preprocess_text;"
    "s = spec.load();"
    f"phrases = {PHRASES!r};"
    "print('|'.join(preprocess_text(p, s) for p in phrases))"
)


def _run(seed: str) -> str:
    environment = {**os.environ, "PYTHONHASHSEED": seed}
    completed = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout


class DeterminismTests(unittest.TestCase):
    def test_preprocess_is_stable_across_hash_seeds(self) -> None:
        self.assertEqual(_run("0"), _run("1"))


if __name__ == "__main__":
    unittest.main()
