#!/usr/bin/env python3
"""Gazebo + robot + bridges for unknown-map exploration, without global cleanup.

``arv_bringup/sim.launch.py`` registers a shutdown hook that runs ``arv_kill.sh``,
which kills every Gazebo on the machine. Exploration may run next to another
agent's simulation, so this launch starts the same pieces (world, Burger,
bridges, robot_state_publisher) and leaves cleanup to the scoped process group
of ``scripts/arv_explore.sh``. It is deliberately self-contained.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (
    AppendEnvironmentVariable,
    DeclareLaunchArgument,
    IncludeLaunchDescription,
    OpaqueFunction,
    TimerAction,
)
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def _repo_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "sites").is_dir() and (parent / "src" / "arv_explore").is_dir():
            return parent
    return here.parents[3]


def launch_setup(context, *args, **kwargs):
    house = LaunchConfiguration("house").perform(context)
    gui = LaunchConfiguration("gui").perform(context).lower() in ("true", "1")
    use_sim_time = LaunchConfiguration("use_sim_time").perform(context).lower() in ("true", "1")
    site_arg = LaunchConfiguration("site").perform(context)
    site_path = Path(site_arg) if site_arg else _repo_root() / "sites" / f"site_{house}.yaml"

    start = [0.0, 0.0, 0.0]
    if site_path.exists():
        data = yaml.safe_load(site_path.read_text(encoding="utf-8")) or {}
        start = list(data.get("start_world") or [0.0, 0.0, 0.0])

    bringup = Path(get_package_share_directory("arv_bringup"))
    world = bringup / "worlds" / f"{house}.sdf"
    if not world.exists():
        world = _repo_root() / "src" / "arv_bringup" / "worlds" / f"{house}.sdf"
    if not world.exists():
        raise RuntimeError(f"world not found for {house!r}")

    turtlebot_models = Path(get_package_share_directory("turtlebot3_gazebo")) / "models"
    arv_models = bringup / "models"
    gz_launch = Path(get_package_share_directory("ros_gz_sim")) / "launch" / "gz_sim.launch.py"
    actions = [
        AppendEnvironmentVariable("GZ_SIM_RESOURCE_PATH", str(turtlebot_models)),
        AppendEnvironmentVariable("GZ_SIM_RESOURCE_PATH", str(arv_models)),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(gz_launch)),
            launch_arguments={
                "gz_args": f"-r -s -v2 {world}",
                "on_exit_shutdown": "true",
            }.items(),
        ),
    ]
    if gui:
        actions.append(
            IncludeLaunchDescription(
                PythonLaunchDescriptionSource(str(gz_launch)),
                launch_arguments={"gz_args": "-g -v2", "on_exit_shutdown": "false"}.items(),
            )
        )

    robot_sdf = arv_models / "turtlebot3_burger" / "model.sdf"
    if not robot_sdf.exists():
        robot_sdf = turtlebot_models / "turtlebot3_burger" / "model.sdf"
    actions.append(
        TimerAction(
            period=3.0,
            actions=[
                Node(
                    package="ros_gz_sim",
                    executable="create",
                    name="spawn_burger",
                    arguments=[
                        "-name", "burger",
                        "-file", str(robot_sdf),
                        "-x", str(start[0]),
                        "-y", str(start[1]),
                        "-z", "0.01",
                        "-Y", str(start[2] if len(start) > 2 else 0.0),
                    ],
                    output="screen",
                )
            ],
        )
    )
    actions.append(
        Node(
            package="ros_gz_bridge",
            executable="parameter_bridge",
            name="gz_bridge",
            parameters=[
                {
                    "config_file": str(bringup / "config" / "bridge.yaml"),
                    "use_sim_time": use_sim_time,
                }
            ],
            output="screen",
        )
    )
    urdf = Path(get_package_share_directory("turtlebot3_gazebo")) / "urdf" / "turtlebot3_burger.urdf"
    actions.append(
        Node(
            package="robot_state_publisher",
            executable="robot_state_publisher",
            name="robot_state_publisher",
            parameters=[
                {
                    "robot_description": urdf.read_text(encoding="utf-8"),
                    "use_sim_time": use_sim_time,
                }
            ],
            output="screen",
        )
    )
    return actions


def generate_launch_description() -> LaunchDescription:
    return LaunchDescription(
        [
            DeclareLaunchArgument("house", default_value="msd-040a1411-piso-compacto"),
            DeclareLaunchArgument("site", default_value=""),
            DeclareLaunchArgument("gui", default_value="false"),
            DeclareLaunchArgument("use_sim_time", default_value="true"),
            OpaqueFunction(function=launch_setup),
        ]
    )
