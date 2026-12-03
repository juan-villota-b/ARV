from glob import glob

from setuptools import find_packages, setup

package_name = "arv_explore"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=["test"]),
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        ("share/" + package_name + "/launch", glob("launch/*.launch.py")),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="Juan David",
    maintainer_email="juan@example.com",
    description="ARV autonomous mapping route and frontier exploration",
    license="MIT",
    entry_points={
        "console_scripts": [
            "map_route = arv_explore.map_route:main",
            "explore = arv_explore.explore:main",
        ],
    },
)
