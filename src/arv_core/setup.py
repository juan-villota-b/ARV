from setuptools import find_packages, setup

package_name = "arv_core"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=["test"]),
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="Juan David",
    maintainer_email="juan@example.com",
    description="ARV deterministic skill layer",
    license="MIT",
    tests_require=["pytest"],
    entry_points={
        "console_scripts": [
            "cortex_bridge = arv_core.nodes.cortex_bridge:main",
            "task_manager = arv_core.nodes.task_manager:main",
            "arv_console = arv_core.nodes.console_cli:main",
            "teach_waypoint = arv_core.nodes.teach_waypoint:main",
            "clock_throttle = arv_core.nodes.clock_throttle:main",
        ],
    },
)
