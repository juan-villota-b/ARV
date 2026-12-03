#!/usr/bin/env python3
"""Export an ARV site to the CORTEX place vocabulary (JSON).

CORTEX resolves place names against its own ``configs/site*.json``. If that
file advertises rooms the ARV site does not have ("oficina"), CORTEX accepts the
order and ARV rejects it later. Exporting the actual site keeps both halves on
the same vocabulary without retraining the model.

Usage:
  tools/site_to_cortex.py                     # every site_msd-*.yaml
  tools/site_to_cortex.py sites/site_x.yaml   # one site
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "arv_core"))
sys.path.insert(0, str(ROOT / "src" / "arv_explore"))

from arv_explore.naming import cortex_dict_from_site  # noqa: E402


def export(site_path: Path, output: Path | None = None) -> Path:
    """Write the CORTEX vocabulary for a site.

    The labeler calls this same function after writing the site, so the GUI
    and the CLI cannot diverge. ``output`` lets it write to a temporary path
    during tests.
    """
    data = yaml.safe_load(site_path.read_text(encoding="utf-8")) or {}
    slug = site_path.stem.removeprefix("site_")
    if output is None:
        output = ROOT / "cortex" / "configs" / f"site_{slug}.json"
    payload = cortex_dict_from_site(data)
    try:
        source = site_path.relative_to(ROOT)
    except ValueError:
        source = site_path
    payload["description"] = f"Generado por tools/site_to_cortex.py desde {source}"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sites", nargs="*", help="site YAML files (default: all site_msd-*.yaml)")
    args = parser.parse_args()
    paths = [Path(item) for item in args.sites] or sorted(
        (ROOT / "sites").glob("site_msd-*.yaml")
    )
    for path in paths:
        print(f"{export(path)}")


if __name__ == "__main__":
    main()
