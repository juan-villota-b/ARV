#!/usr/bin/env python3
"""Start Gazebo Sim with an ARV house, the TurtleBot3 and the ROS bridges."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (
    AppendEnvironmentVariable,
    DeclareLaunchArgument,
    ExecuteProcess,
    IncludeLaunchDescription,
    OpaqueFunction,
    RegisterEventHandler,
    TimerAction,
)
from launch.conditions import IfCondition
from launch.event_handlers import OnShutdown
from launch.launch_description_sources import PythonLaunchDescriptionSource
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


def _site_for(house: str, site_arg: str) -> Path | None:
    if site_arg:
        return Path(site_arg)
    candidate = _repo_root() / "sites" / f"site_{house}.yaml"
    return candidate if candidate.exists() else None


def launch_setup(context, *args, **kwargs):
    house = LaunchConfiguration("house").perform(context)
    gui = LaunchConfiguration("gui").perform(context).lower() in ("true", "1")
    site_arg = LaunchConfiguration("site").perform(context)
    use_sim_time = LaunchConfiguration("use_sim_time").perform(context).lower() in ("true", "1")

    share = Path(get_package_share_directory("arv_bringup"))
    world = share / "worlds" / f"{house}.sdf"
    if not world.exists():
        repo_world = _repo_root() / "src" / "arv_bringup" / "worlds" / f"{house}.sdf"
        world = repo_world if repo_world.exists() else world
    if not world.exists():
        raise RuntimeError(
            f"world for house {house!r} not found; run tools/plan2world.py for maps/plans/{house}.json"
        )

    site_path = _site_for(house, site_arg)
    start = [0.0, 0.0, 0.0]
    if site_path is not None and site_path.exists():
        data = yaml.safe_load(site_path.read_text(encoding="utf-8")) or {}
        start = list(data.get("start_world") or [0.0, 0.0, 0.0])

    # Always start the server headless; when a GUI is requested it is a
    # separate client below. Without "-s" gz sim starts its own GUI and the
    # extra client opens a second window.
    gz_args = ["-r", "-s", "-v2", str(world)]

    gz_sim_launch = Path(get_package_share_directory("ros_gz_sim")) / "launch" / "gz_sim.launch.py"
    gz_server = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(str(gz_sim_launch)),
        launch_arguments={"gz_args": " ".join(gz_args), "on_exit_shutdown": "true"}.items(),
    )
    turtlebot_models = Path(get_package_share_directory("turtlebot3_gazebo")) / "models"
    arv_models = _repo_root() / "src" / "arv_bringup" / "models"
    actions = [
        # The resource path must be set before the Gazebo server starts.
        AppendEnvironmentVariable("GZ_SIM_RESOURCE_PATH", str(turtlebot_models)),
        AppendEnvironmentVariable("GZ_SIM_RESOURCE_PATH", str(arv_models)),
        gz_server,
    ]

    if gui:
        gz_client = IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(gz_sim_launch)),
            launch_arguments={"gz_args": "-g -v2", "on_exit_shutdown": "false"}.items(),
        )
        actions.append(gz_client)

    # Local Burger model with sane contact friction: the stock one uses
    # mu=100000 on the wheels and a frictional caster, which drags the base
    # sideways and makes wheel odometry diverge from the real pose.
    robot_sdf = arv_models / "turtlebot3_burger" / "model.sdf"
    if not robot_sdf.exists():
        robot_sdf = turtlebot_models / "turtlebot3_burger" / "model.sdf"
    spawn = Node(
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
    actions.append(TimerAction(period=3.0, actions=[spawn]))

    bridge_config = str(share / "config" / "bridge.yaml")
    actions.append(
        Node(
            package="ros_gz_bridge",
            executable="parameter_bridge",
            name="gz_bridge",
            parameters=[{"config_file": bridge_config, "use_sim_time": use_sim_time}],
            output="screen",
        )
    )

    urdf = Path(get_package_share_directory("turtlebot3_gazebo")) / "urdf" / "turtlebot3_burger.urdf"
    robot_description = urdf.read_text(encoding="utf-8")
    actions.append(
        Node(
            package="robot_state_publisher",
            executable="robot_state_publisher",
            name="robot_state_publisher",
            parameters=[{"robot_description": robot_description, "use_sim_time": use_sim_time}],
            output="screen",
        )
    )

    cleanup_script = _repo_root() / "scripts" / "arv_kill.sh"
    if cleanup_script.exists():
        actions.append(
            RegisterEventHandler(
                OnShutdown(
                    on_shutdown=[
                        ExecuteProcess(
                            cmd=["bash", str(cleanup_script), "--process-only"],
                            output="screen",
                        )
                    ]
                )
            )
        )
    return actions


def generate_launch_description() -> LaunchDescription:
    return LaunchDescription(
        [
            DeclareLaunchArgument("house", default_value="msd-040a1411-piso-compacto", description="House slug under worlds/"),
            DeclareLaunchArgument("site", default_value="", description="Optional site YAML"),
            DeclareLaunchArgument("gui", default_value="false", description="Open the Gazebo GUI"),
            DeclareLaunchArgument("use_sim_time", default_value="true"),
            OpaqueFunction(function=launch_setup),
        ]
    )
