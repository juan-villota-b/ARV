import glob
import os

from setuptools import setup

package_name = "arv_bringup"


def existing(pattern: str) -> list[str]:
    """Glob that ignores broken symlinks left in build/ by removed fixtures."""
    return [path for path in glob.glob(pattern) if os.path.exists(path)]


setup(
    name=package_name,
    version="0.1.0",
    packages=[package_name],
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        ("share/" + package_name + "/launch", existing("launch/*.py")),
        ("share/" + package_name + "/config", existing("config/*.yaml")),
        ("share/" + package_name + "/worlds", existing("worlds/*.sdf")),
        ("share/" + package_name + "/rviz", existing("rviz/*.rviz")),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="Juan David",
    maintainer_email="juan@example.com",
    description="ARV launch and configuration",
    license="MIT",
)
