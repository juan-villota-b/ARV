#!/usr/bin/env python3
"""ARV Studio: GUI-first map, Gazebo and command console.

The window is the first thing that opens. It shows the live occupancy map
inside the interface (no RViz required), and drives the same backend as
``scripts/arv_flow.sh``:

  Mapa     -> Explorar / Nombrar / Navegar / Patrullar / Detener
  Gazebo   -> open the Gazebo client for the running simulation
  Consola  -> type a Spanish order and see /arv/plan + /arv/skill_result

Run it through the wrapper so ROS and the workspace are sourced:

  scripts/arv_app.sh
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "arv_core"))
sys.path.insert(0, str(ROOT / "src" / "arv_explore"))

DEFAULT_HOUSE = "msd-040a1411-piso-compacto"
MAP_READY_COVERAGE = 0.60
MAP_READY_MIN_ROOM = 0.20


class RosBridge:
    """Small rclpy node behind a lock; the Tk thread only reads snapshots."""

    def __init__(self) -> None:
        import rclpy
        from nav_msgs.msg import OccupancyGrid, Path
        from rclpy.node import Node
        from rclpy.qos import DurabilityPolicy, QoSProfile
        from std_msgs.msg import String

        self.rclpy = rclpy
        self.lock = threading.Lock()
        self.map = None
        self.path: list[tuple[float, float]] = []
        self.pose: tuple[float, float, float] | None = None
        self.nearest = None
        self.skill = "idle"
        self.exploration: dict | None = None
        self.messages: queue.Queue[str] = queue.Queue()

        rclpy.init()
        self.node = Node("arv_gui")
        qos = QoSProfile(depth=1)
        qos.durability = DurabilityPolicy.TRANSIENT_LOCAL
        self.text_pub = self.node.create_publisher(String, "/arv/text", 10)
        self.node.create_subscription(OccupancyGrid, "/map", self._on_map, qos)
        self.node.create_subscription(Path, "/arv/route", self._on_route, qos)
        self.node.create_subscription(String, "/arv/status", self._on_status, 10)
        self.node.create_subscription(String, "/arv/skill_result", self._on_result, 10)
        self.node.create_subscription(String, "/arv/plan", self._on_plan, 10)
        self.node.create_subscription(
            String, "/arv/exploration_status", self._on_exploration, 10
        )
        self.thread = threading.Thread(target=rclpy.spin, args=(self.node,), daemon=True)
        self.thread.start()

    def _on_map(self, msg) -> None:
        with self.lock:
            self.map = msg

    def _on_route(self, msg) -> None:
        with self.lock:
            self.path = [
                (p.pose.position.x, p.pose.position.y) for p in msg.poses
            ]

    def _on_status(self, msg) -> None:
        try:
            data = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        pose = data.get("pose") or {}
        with self.lock:
            if {"x", "y", "yaw"} <= set(pose):
                self.pose = (float(pose["x"]), float(pose["y"]), float(pose["yaw"]))
            self.nearest = data.get("nearest")
            self.skill = data.get("active_skill", self.skill)

    def _on_result(self, msg) -> None:
        self.messages.put("[result] " + msg.data)

    def _on_plan(self, msg) -> None:
        try:
            data = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        plan = data.get("plan", {})
        if plan.get("accepted"):
            skills = [step.get("skill") for step in plan.get("steps", [])]
            self.messages.put(f"[plan] {len(skills)} step(s): {skills}")
        else:
            self.messages.put(f"[plan] rejected: {'; '.join(plan.get('errors', []))}")

    def _on_exploration(self, msg) -> None:
        try:
            payload = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        with self.lock:
            self.exploration = payload
        stats = payload.get("stats") or {}
        self.messages.put(
            "[explore] {state} · {m2} m² · {frontiers} fronteras · {reason}".format(
                state=payload.get("state", "?"),
                m2=stats.get("known_free_m2", "?"),
                frontiers=stats.get("frontiers", "?"),
                reason=payload.get("reason", ""),
            )
        )

    def send_text(self, text: str) -> None:
        from std_msgs.msg import String

        self.text_pub.publish(String(data=text))

    def snapshot(self):
        with self.lock:
            return (
                self.map,
                list(self.path),
                self.pose,
                self.nearest,
                self.skill,
                self.exploration,
            )

    def shutdown(self) -> None:
        try:
            self.node.destroy_node()
        finally:
            if self.rclpy.ok():
                self.rclpy.shutdown()


class App:
    def __init__(self) -> None:
        import tkinter as tk
        from tkinter import ttk

        self.tk = tk
        self.ttk = ttk
        self.window = tk.Tk()
        self.window.title("ARV Studio — mapa, Gazebo y consola")
        self.window.geometry("1080x760")
        self.house = tk.StringVar(value=DEFAULT_HOUSE)
        self.status = tk.StringVar(value="Listo")
        self.queue: queue.Queue[str] = queue.Queue()
        self.process: subprocess.Popen[str] | None = None
        self.photo = None
        self._map_key = None
        self.bridge: RosBridge | None = None
        self._build()
        self._start_ros()
        self._load_preloaded_map()
        self.window.after(150, self._poll)
        self.window.protocol("WM_DELETE_WINDOW", self._close)

    # ------------------------------------------------------------------ ui
    def _build(self) -> None:
        tk, ttk = self.tk, self.ttk
        header = ttk.Frame(self.window, padding=8)
        header.pack(fill="x")
        ttk.Label(header, text="Casa:").pack(side="left")
        ttk.Entry(header, textvariable=self.house, width=40).pack(side="left", padx=6)
        ttk.Button(header, text="Recargar", command=self._load_preloaded_map).pack(
            side="left"
        )
        ttk.Label(header, textvariable=self.status).pack(side="right")

        self.tabs = ttk.Notebook(self.window)
        self.tabs.pack(fill="both", expand=True, padx=8, pady=4)

        map_tab = ttk.Frame(self.tabs)
        self.tabs.add(map_tab, text="Mapa")
        self.map_info = tk.StringVar(value="Sin /map todavía")
        ttk.Label(map_tab, textvariable=self.map_info, padding=(6, 3)).pack(fill="x")
        self.canvas = tk.Canvas(map_tab, background="#20262c", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        controls = ttk.Frame(map_tab, padding=6)
        controls.pack(fill="x")
        self.explore_btn = ttk.Button(
            controls, text="1. Explorar y mapear", command=self.explore
        )
        self.explore_btn.pack(side="left", padx=3)
        self.label_btn = ttk.Button(
            controls, text="2. Nombrar habitaciones", command=self.label
        )
        self.label_btn.pack(side="left", padx=3)
        self.nav_btn = ttk.Button(
            controls, text="3. Navegar ahora", command=self.navigate
        )
        self.nav_btn.pack(side="left", padx=3)
        self.patrol_btn = ttk.Button(
            controls, text="4. Patrullar toda la casa", command=self.patrol
        )
        self.patrol_btn.pack(side="left", padx=3)
        ttk.Button(controls, text="Detener", command=self.stop).pack(side="right", padx=3)

        gz_tab = ttk.Frame(self.tabs)
        self.tabs.add(gz_tab, text="Gazebo")
        ttk.Label(
            gz_tab,
            text="Gazebo se abre como cliente de la simulación que ya está corriendo.",
            padding=12,
        ).pack(anchor="w")
        ttk.Button(gz_tab, text="Abrir Gazebo GUI", command=self.open_gazebo).pack(
            anchor="w", padx=12
        )

        console_tab = ttk.Frame(self.tabs)
        self.tabs.add(console_tab, text="Consola de comandos")
        row = ttk.Frame(console_tab, padding=6)
        row.pack(fill="x")
        self.command = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.command)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda _event: self.send_command())
        ttk.Button(row, text="Enviar", command=self.send_command).pack(
            side="left", padx=4
        )
        self.console = tk.Text(console_tab, height=20, wrap="word", state="disabled")
        self.console.pack(fill="both", expand=True, padx=8, pady=(0, 8))

    def _start_ros(self) -> None:
        try:
            self.bridge = RosBridge()
            self.write_console("ROS listo; esperando /map y /arv/status")
        except Exception as exc:  # noqa: BLE001
            self.status.set(f"ROS no disponible: {exc}")

    def _load_preloaded_map(self) -> None:
        house = self.house.get().strip() or DEFAULT_HOUSE
        explored = ROOT / "maps" / f"{house}_explored.yaml"
        canonical = ROOT / "maps" / f"{house}.yaml"
        path = explored if explored.exists() else canonical
        coverage = self._coverage(house)
        marker = Path(str(path)).with_suffix(".ready") if path.exists() else None
        complete = bool(marker and marker.exists()) or bool(
            coverage
            and coverage.get("known_fraction", 0.0) >= MAP_READY_COVERAGE
            and coverage.get("min_room_coverage", 0.0) >= MAP_READY_MIN_ROOM
        )
        site = ROOT / "sites" / f"site_{house}_nombres.yaml"
        if path.exists():
            self._draw_file_map(path)
            if complete:
                self.explore_btn.configure(state="disabled", text="Mapa completo")
                pct = (
                    f" ({coverage['known_fraction'] * 100:.0f}%)"
                    if coverage
                    else ""
                )
                self.status.set(f"Mapa completo{pct} — elegí Nombrar o Navegar")
            else:
                pct = (
                    f"{coverage['known_fraction'] * 100:.0f}%"
                    if coverage
                    else "sin reporte"
                )
                self.explore_btn.configure(
                    state="normal", text="1. Mapear de nuevo"
                )
                self.status.set(
                    f"Mapa parcial ({pct}) — re-mapeá hasta que esté completo"
                )
        else:
            self.explore_btn.configure(state="normal", text="1. Explorar y mapear")
            self.status.set("Sin mapa: elegí Explorar")
        self.label_btn.configure(state="normal" if complete else "disabled")
        self.nav_btn.configure(
            state="normal" if complete and site.exists() else "disabled"
        )
        self.patrol_btn.configure(state="normal" if site.exists() else "disabled")
        if complete and not site.exists():
            self.status.set(
                "Mapa completo — elegí Nombrar habitaciones antes de navegar"
            )

    @staticmethod
    def _coverage(house: str) -> dict | None:
        report = ROOT / "docs" / "evidence" / f"exploration_{house}.json"
        if not report.exists():
            return None
        try:
            data = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return data.get("coverage")

    def _draw_file_map(self, path: Path) -> None:
        try:
            from arv_core.grid_planner import GridMap

            grid = GridMap.load(path)
            pixels = bytes(
                0 if value == 0 else 255 if value >= 250 else 170
                for value in grid.data
            )
            from PIL import Image, ImageTk

            image = Image.frombytes("L", (grid.width, grid.height), pixels)
            self._render(image, grid.origin_x, grid.origin_y, grid.resolution)
        except Exception as exc:  # noqa: BLE001
            self.status.set(f"No pude dibujar {path.name}: {exc}")

    def _render(
        self,
        image,
        origin_x: float,
        origin_y: float,
        resolution: float,
        pose=None,
        path=None,
    ) -> None:
        from PIL import Image, ImageDraw, ImageTk

        width, height = image.size
        scale = min(1000 / width, 640 / height, 4.0)
        shown = image.resize(
            (max(1, int(width * scale)), max(1, int(height * scale))),
            Image.Resampling.NEAREST,
        ).convert("RGB")
        draw = ImageDraw.Draw(shown)

        def pixel(x: float, y: float) -> tuple[int, int]:
            return (
                int((x - origin_x) / resolution * scale),
                int((height - (y - origin_y) / resolution) * scale),
            )

        if path:
            points = [pixel(x, y) for x, y in path]
            if len(points) > 1:
                draw.line(points, fill=(0, 210, 90), width=3)
        if pose:
            x, y, _yaw = pose
            px, py = pixel(x, y)
            draw.ellipse((px - 6, py - 6, px + 6, py + 6), fill=(230, 50, 50))
            draw.line((px, py, px + 14, py), fill=(230, 50, 50), width=2)
        self.photo = ImageTk.PhotoImage(shown)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)

    def _draw_live_map(self, msg) -> None:
        from PIL import Image

        info = msg.info
        width, height = info.width, info.height
        # OccupancyGrid is bottom-up; PIL needs top-down.
        row = []
        for image_row in range(height):
            j = height - 1 - image_row
            for i in range(width):
                value = msg.data[j * width + i]
                row.append(0 if value >= 65 else 255 if 0 <= value < 20 else 170)
        image = Image.frombytes("L", (width, height), bytes(row))
        _map, path, pose, _nearest, _skill, _exploration = (
            self.bridge.snapshot() if self.bridge else (None, [], None, None, "", None)
        )
        self._render(image, info.origin.position.x, info.origin.position.y, info.resolution, pose, path)

    # -------------------------------------------------------------- helpers
    def write_console(self, text: str) -> None:
        self.console.configure(state="normal")
        self.console.insert("end", text + "\n")
        self.console.see("end")
        self.console.configure(state="disabled")

    def _poll(self) -> None:
        while True:
            try:
                text = self.queue.get_nowait()
            except queue.Empty:
                break
            self.write_console(text)
        if self.bridge is not None:
            while True:
                try:
                    text = self.bridge.messages.get_nowait()
                except queue.Empty:
                    break
                self.write_console(text)
            msg, path, pose, nearest, skill, exploration = self.bridge.snapshot()
            if exploration:
                stats = exploration.get("stats") or {}
                self.map_info.set(
                    "Mapeo: {state} · {m2} m² libres · {frontiers} fronteras · {reason}".format(
                        state=exploration.get("state", "?"),
                        m2=stats.get("known_free_m2", "?"),
                        frontiers=stats.get("frontiers", "?"),
                        reason=exploration.get("reason", ""),
                    )
                )
            if msg is not None:
                key = (
                    msg.header.stamp.sec,
                    msg.header.stamp.nanosec,
                    tuple(path),
                    pose,
                )
                if key != self._map_key:
                    self._map_key = key
                    self._draw_live_map(msg)
                self.status.set(
                    f"{skill} · nearest={nearest} · pose="
                    + (
                        f"({pose[0]:.2f}, {pose[1]:.2f})" if pose else "?"
                    )
                )
            elif pose is not None:
                self.status.set(
                    f"{skill} · nearest={nearest} · pose=({pose[0]:.2f}, {pose[1]:.2f})"
                )
        if self.process is not None and self.process.poll() is not None:
            code = self.process.returncode
            self.status.set("Listo" if code == 0 else f"Proceso terminado (código {code})")
            self.process = None
            self._load_preloaded_map()
        self.window.after(150, self._poll)

    def _run(self, *args: str) -> None:
        if self.process is not None and self.process.poll() is None:
            self.status.set("Hay un proceso en marcha; usá Detener")
            return
        cmd = ["bash", str(ROOT / "scripts" / "arv_flow.sh"), *args]
        self.write_console("$ " + " ".join(cmd))
        self.status.set("Ejecutando: " + " ".join(args))
        env = dict(os.environ)
        env.setdefault("PYTHONUNBUFFERED", "1")
        self.process = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        assert self.process.stdout is not None
        threading.Thread(
            target=self._read, args=(self.process.stdout,), daemon=True
        ).start()

    def _read(self, stream) -> None:
        for line in stream:
            self.queue.put(line.rstrip())

    def _house(self) -> str:
        return self.house.get().strip() or DEFAULT_HOUSE

    # -------------------------------------------------------------- actions
    def explore(self) -> None:
        self._run("explore", self._house(), "--no-rviz", "--timeout=1800")

    def label(self) -> None:
        self._run("label", self._house())

    def navigate(self) -> None:
        self._run("navigate", self._house(), "--no-rviz")

    def patrol(self) -> None:
        self._run("patrol", self._house(), "1")

    def stop(self) -> None:
        subprocess.Popen(
            ["bash", str(ROOT / "scripts" / "arv_flow.sh"), "stop"],
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.status.set("Deteniendo backend")

    def open_gazebo(self) -> None:
        if subprocess.run(
            ["pgrep", "-f", "gz-sim-main"], capture_output=True
        ).returncode != 0:
            self.status.set("No hay simulación corriendo; explorá o navegá primero")
            return
        subprocess.Popen(
            ["bash", str(ROOT / "scripts" / "arv_gui.sh")],
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.status.set("Gazebo GUI abierto")

    def send_command(self) -> None:
        text = self.command.get().strip()
        if not text or self.bridge is None:
            return
        self.write_console(f"arv> {text}")
        self.bridge.send_text(text)
        self.command.set("")

    def _close(self) -> None:
        if self.bridge is not None:
            self.bridge.shutdown()
        self.window.destroy()

    def run(self) -> None:
        self.window.mainloop()


def main() -> None:
    App().run()


if __name__ == "__main__":
    main()
