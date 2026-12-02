import glob
import os

from setuptools import setup

package_name = "arv_bringup"

setup(
    name=package_name,
    version="0.1.0",
    packages=[package_name],
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        ("share/" + package_name + "/launch", glob.glob("launch/*.py")),
        ("share/" + package_name + "/config", glob.glob("config/*.yaml")),
        ("share/" + package_name + "/worlds", glob.glob("worlds/*.sdf")),
        ("share/" + package_name + "/materials", glob.glob("materials/*.png")),
        ("share/" + package_name + "/rviz", glob.glob("rviz/*.rviz")),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="Juan David",
    maintainer_email="juan@example.com",
    description="ARV launch and configuration",
    license="MIT",
)
