"""Compatibility shim: the grid planner now lives in :mod:`arv_core.grid_planner`.

The executor needs the same A* the mapping route uses, and ``arv_explore``
already depends on ``arv_core`` (motion/site), so keeping a second copy here
would either duplicate the algorithm or invert the dependency. Import from
``arv_core.grid_planner`` in new code; this module keeps the old import path
working for ``map_route`` and the existing tests.
"""

from __future__ import annotations

from arv_core.grid_planner import (  # noqa: F401
    GridMap,
    RoutePlan,
    astar,
    astar_cells,
    plan_route,
    resample,
)

__all__ = ["GridMap", "RoutePlan", "astar", "astar_cells", "plan_route", "resample"]
