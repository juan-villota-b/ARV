#!/usr/bin/env python3
"""Explore an unknown house: SLAM plus the frontier law.

Start the simulation first (``scripts/arv_sim.sh start <house>``), then:

    ros2 launch arv_explore explore.launch.py house:=msd-040a1411-piso-compacto

The launch starts slam_toolbox and the ``explore`` node. It does not start Nav2:
the house is unknown, so the exploration controller plans and drives on the map
it is building. Save the map after the node reports ``/arv/exploration_done``.
"""

from __future__ import annotations

from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, EmitEvent, IncludeLaunchDescription, RegisterEventHandler
from launch.event_handlers import OnProcessExit
from launch.events import Shutdown
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    slam_launch = (
        Path(get_package_share_directory("slam_toolbox")) / "launch" / "online_async_launch.py"
    )
    slam_params = (
        Path(get_package_share_directory("arv_bringup")) / "config" / "slam_mapping.yaml"
    )
    slam = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(str(slam_launch)),
        launch_arguments={
            "use_sim_time": LaunchConfiguration("use_sim_time"),
            "slam_params_file": str(slam_params),
        }.items(),
    )
    explorer = Node(
        package="arv_explore",
        executable="explore",
        name="explore",
        parameters=[
            {
                "use_sim_time": LaunchConfiguration("use_sim_time"),
                "min_frontier_cells": LaunchConfiguration("min_frontier_cells"),
                "max_runtime_s": LaunchConfiguration("max_runtime_s"),
                "trajectory_path": LaunchConfiguration("trajectory_path"),
            }
        ],
        output="screen",
    )
    # The SLAM node is useful only while the explorer runs; closing the launch
    # when the explorer finishes avoids leaving slam_toolbox running.
    shutdown = RegisterEventHandler(
        OnProcessExit(target_action=explorer, on_exit=[EmitEvent(event=Shutdown())])
    )
    return LaunchDescription(
        [
            DeclareLaunchArgument("house", default_value="msd-040a1411-piso-compacto"),
            DeclareLaunchArgument("use_sim_time", default_value="true"),
            DeclareLaunchArgument("min_frontier_cells", default_value="4"),
            DeclareLaunchArgument("max_runtime_s", default_value="900"),
            DeclareLaunchArgument("trajectory_path", default_value=""),
            slam,
            explorer,
            shutdown,
        ]
    )
