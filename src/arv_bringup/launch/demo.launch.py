#!/usr/bin/env python3
"""One-command demo: Gazebo + Nav2/AMCL + CORTEX bridge + skill executor."""

from __future__ import annotations

import os
from pathlib import Path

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


def launch_setup(context, *args, **kwargs):
    share = Path(get_package_share_directory("arv_bringup"))
    launch_dir = share / "launch"
    house = LaunchConfiguration("house").perform(context)
    site_arg = LaunchConfiguration("site").perform(context)
    site_path = Path(site_arg) if site_arg else _repo_root() / "sites" / f"site_{house}.yaml"

    sim = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(str(launch_dir / "sim.launch.py")),
        launch_arguments={
            "house": house,
            "site": str(site_path),
            "gui": LaunchConfiguration("gui"),
        }.items(),
    )
    nav2 = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(str(launch_dir / "nav2.launch.py")),
        launch_arguments={
            "house": house,
            "site": str(site_path),
            "slam": "false",
            "map": LaunchConfiguration("map"),
        }.items(),
    )
    arv = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(str(launch_dir / "arv.launch.py")),
        launch_arguments={
            "house": house,
            "site": str(site_path),
            "autostart_cortex": "true",
        }.items(),
    )
    return [sim, nav2, arv]


def generate_launch_description() -> LaunchDescription:
    return LaunchDescription(
        [
            DeclareLaunchArgument("house", default_value="msd-040a1411-piso-compacto"),
            DeclareLaunchArgument("site", default_value=""),
            DeclareLaunchArgument("map", default_value=""),
            DeclareLaunchArgument("gui", default_value="false"),
            OpaqueFunction(function=launch_setup),
        ]
    )
