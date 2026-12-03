#!/usr/bin/env python3
"""Start the ARV language + skill stack (CORTEX bridge and task manager)."""

from __future__ import annotations

import os
from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def _repo_root() -> Path:
    env = os.environ.get("ARV_ROOT")
    if env:
        return Path(env)
    # Source tree, symlink-installed tree and copied install tree all resolve
    # to the same checkout by looking for the repo landmarks.
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "sites").is_dir() and (parent / "src" / "arv_bringup").is_dir():
            return parent
    return here.parents[3]


def launch_setup(context, *args, **kwargs):
    root = _repo_root()
    share = Path(get_package_share_directory("arv_bringup"))
    house = LaunchConfiguration("house").perform(context)
    site_arg = LaunchConfiguration("site").perform(context)
    site_path = Path(site_arg) if site_arg else root / "sites" / f"site_{house}.yaml"
    if not site_path.exists():
        raise RuntimeError(f"site not found: {site_path}")

    affordances = LaunchConfiguration("affordances").perform(context) or str(
        share / "config" / "affordances.yaml"
    )
    use_sim_time = LaunchConfiguration("use_sim_time").perform(context).lower() in ("true", "1")
    autostart = LaunchConfiguration("autostart_cortex").perform(context).lower() in ("true", "1")
    cortex_python = LaunchConfiguration("cortex_python").perform(context) or str(
        root / "cortex" / ".venv" / "bin" / "python"
    )
    # CORTEX must resolve only the rooms this ARV site actually has. The
    # generic config advertises oficina/deposito/patio, so "ve a la oficina"
    # would be accepted by CORTEX and rejected by ARV. tools/site_to_cortex.py
    # exports the real site; fall back to the generic file for older sites.
    cortex_site = root / "cortex" / "configs" / f"site_{house}.json"
    if not cortex_site.exists():
        cortex_site = root / "cortex" / "configs" / "site.json"

    bridge = Node(
        package="arv_core",
        executable="cortex_bridge",
        name="cortex_bridge",
        parameters=[
            {
                "site_path": str(site_path),
                "autostart_service": autostart,
                "cortex_python": cortex_python,
                "cortex_service_script": str(root / "tools" / "cortex_service.py"),
                "cortex_run_dir": str(root / "cortex" / "runs" / "cortex-v4-lite"),
                "cortex_site": str(cortex_site),
            }
        ],
        output="screen",
    )
    manager = Node(
        package="arv_core",
        executable="task_manager",
        name="task_manager",
        parameters=[
            {
                "site_path": str(site_path),
                "affordances_path": affordances,
                "use_sim_time": False,
            }
        ],
        output="screen",
    )
    return [bridge, manager]


def generate_launch_description() -> LaunchDescription:
    return LaunchDescription(
        [
            DeclareLaunchArgument("house", default_value="msd-040a1411-piso-compacto"),
            DeclareLaunchArgument("site", default_value=""),
            DeclareLaunchArgument("affordances", default_value=""),
            DeclareLaunchArgument("use_sim_time", default_value="true"),
            DeclareLaunchArgument("autostart_cortex", default_value="true"),
            DeclareLaunchArgument("cortex_python", default_value=""),
            OpaqueFunction(function=launch_setup),
        ]
    )
