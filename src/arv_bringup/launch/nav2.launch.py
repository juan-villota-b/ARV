#!/usr/bin/env python3
"""Start the Nav2 stack for an ARV house, with SLAM (mapping) or AMCL (localizing)."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, OpaqueFunction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration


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


def _site_path(house: str, site_arg: str) -> Path:
    if site_arg:
        return Path(site_arg)
    return _repo_root() / "sites" / f"site_{house}.yaml"


def launch_setup(context, *args, **kwargs):
    house = LaunchConfiguration("house").perform(context)
    site_arg = LaunchConfiguration("site").perform(context)
    slam = LaunchConfiguration("slam").perform(context).lower() in ("true", "1")
    map_arg = LaunchConfiguration("map").perform(context)
    use_sim_time = LaunchConfiguration("use_sim_time").perform(context).lower() in ("true", "1")
    use_composition = LaunchConfiguration("use_composition").perform(context).lower() in ("true", "1")

    share = Path(get_package_share_directory("arv_bringup"))
    default_params = "nav2_mapping.yaml" if slam else "nav2_burger.yaml"
    params_file = LaunchConfiguration("params_file").perform(context) or str(
        share / "config" / default_params
    )

    map_path = map_arg
    if not map_path and not slam:
        site_path = _site_path(house, site_arg)
        if site_path.exists():
            data = yaml.safe_load(site_path.read_text(encoding="utf-8")) or {}
            raw = data.get("map")
            if raw:
                candidate = Path(raw)
                if not candidate.is_absolute():
                    candidate = site_path.parent / candidate
                map_path = str(candidate)
    if not slam and (not map_path or not Path(map_path).exists()):
        raise RuntimeError(
            f"no map for house {house!r} ({map_path!r}); run the mapping script first "
            "or pass map:=/absolute/path.yaml"
        )

    bringup = Path(get_package_share_directory("nav2_bringup")) / "launch" / "bringup_launch.py"
    nav2 = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(str(bringup)),
        launch_arguments={
            "slam": "True" if slam else "False",
            "map": map_path,
            "params_file": params_file,
            "use_sim_time": "True" if use_sim_time else "False",
            "autostart": "True",
            "use_composition": "True" if use_composition else "False",
            "use_respawn": "False",
            "use_keepout_zones": "False",
            "use_speed_zones": "False",
        }.items(),
    )
    return [nav2]


def generate_launch_description() -> LaunchDescription:
    return LaunchDescription(
        [
            DeclareLaunchArgument("house", default_value="msd-040a1411-piso-compacto"),
            DeclareLaunchArgument("site", default_value=""),
            DeclareLaunchArgument("slam", default_value="false"),
            DeclareLaunchArgument("map", default_value=""),
            DeclareLaunchArgument("params_file", default_value=""),
            DeclareLaunchArgument("use_sim_time", default_value="true"),
            DeclareLaunchArgument("use_composition", default_value="true"),
            OpaqueFunction(function=launch_setup),
        ]
    )
