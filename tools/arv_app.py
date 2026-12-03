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
import math
import os
import queue
import signal
import subprocess
import sys
import threading
import time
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
        from rclpy.time import Time
        from std_msgs.msg import String
        from tf2_ros import Buffer, TransformListener

        self.rclpy = rclpy
        self._Time = Time
        self.lock = threading.Lock()
        self.map = None
        self.map_version = 0
        self.path: list[tuple[float, float]] = []
        self.pose: tuple[float, float, float] | None = None
        self.nearest = None
        self.skill = "idle"
        self.exploration: dict | None = None
        self.messages: queue.Queue[str] = queue.Queue()

        rclpy.init()
        self.node = Node("arv_gui")
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self.node)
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
            self.map_version += 1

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
            pose = payload.get("pose")
            if isinstance(pose, (list, tuple)) and len(pose) == 3:
                self.pose = (float(pose[0]), float(pose[1]), float(pose[2]))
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

    def _pose_from_tf(self) -> tuple[float, float, float] | None:
        """Robot pose from SLAM/navigation TF, independent of /arv/status."""
        try:
            transform = self.tf_buffer.lookup_transform(
                "map", "base_footprint", self._Time()
            )
        except Exception:  # noqa: BLE001 - TF not ready
            return None
        translation = transform.transform.translation
        rotation = transform.transform.rotation
        yaw = math.atan2(
            2.0 * (rotation.w * rotation.z + rotation.x * rotation.y),
            1.0 - 2.0 * (rotation.y * rotation.y + rotation.z * rotation.z),
        )
        return (translation.x, translation.y, yaw)

    def clear_map(self) -> None:
        with self.lock:
            self.map = None
            self.map_version += 1
            self.path = []
            self.pose = None
            self.nearest = None
            self.skill = "idle"
            self.exploration = None

    def snapshot(self):
        with self.lock:
            pose = self.pose
            return (
                self.map,
                list(self.path),
                pose if pose is not None else self._pose_from_tf(),
                self.nearest,
                self.skill,
                self.exploration,
                self.map_version,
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
        self.rooms = []
        self.naming = False
        self._grid = None
        self._static_map = None
        self._view = None
        self._map_meta_text = ""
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
        map_header = ttk.Frame(map_tab)
        map_header.pack(fill="x")
        ttk.Label(map_header, textvariable=self.map_info, padding=(6, 3)).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            map_header, text="Mapa en RViz", command=self.open_rviz
        ).pack(side="right", padx=6, pady=3)
        self.canvas = tk.Canvas(map_tab, background="#20262c", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Button-1>", self._on_map_click)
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
        ttk.Button(controls, text="Empezar de cero", command=self.reset_all).pack(
            side="right", padx=3
        )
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
        self._load_names(house)
        explored = ROOT / "maps" / f"{house}_explored.yaml"
        coverage = self._coverage(house) if explored.exists() else None
        site = ROOT / "sites" / f"site_{house}_nombres.yaml"
        complete = False
        if not explored.exists():
            # No explored map: never show the reference plan, it is not a map
            # the robot built (it confused "why does this appear before mapping").
            self._grid = None
            self._static_map = None
            self._view = None
            self.rooms = []
            self.canvas.delete("all")
            self.canvas.create_text(
                480,
                300,
                anchor="center",
                fill="#c8d0d8",
                font=("TkDefaultFont", 15),
                text="Sin mapa todavía\n\nPresioná «1. Explorar y mapear»",
            )
            self.explore_btn.configure(state="normal", text="1. Explorar y mapear")
            self.status.set("Sin mapa: elegí Explorar y mapear")
        else:
            marker = explored.with_suffix(".ready")
            complete = bool(marker.exists()) or bool(
                coverage
                and coverage.get("known_fraction", 0.0) >= MAP_READY_COVERAGE
                and coverage.get("min_room_coverage", 0.0) >= MAP_READY_MIN_ROOM
            )
            self._draw_file_map(explored)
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
                self.explore_btn.configure(state="normal", text="1. Mapear de nuevo")
                self.status.set(
                    f"Mapa parcial ({pct}) — re-mapeá hasta que esté completo"
                )
        self.label_btn.configure(state="normal" if complete else "disabled")
        self.nav_btn.configure(
            state="normal" if complete and site.exists() else "disabled"
        )
        self.patrol_btn.configure(
            state="normal" if complete and site.exists() else "disabled"
        )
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
            from arv_explore.frontier import Grid as FrontierGrid

            self._grid = FrontierGrid.from_yaml(path)
            self._static_map = (image, grid.origin_x, grid.origin_y, grid.resolution)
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
        self._view = (origin_x, origin_y, resolution, height, scale)

        def pixel(x: float, y: float) -> tuple[int, int]:
            return (
                int((x - origin_x) / resolution * scale),
                int((height - (y - origin_y) / resolution) * scale),
            )

        if path:
            points = [pixel(x, y) for x, y in path]
            if len(points) > 1:
                draw.line(points, fill=(0, 210, 90), width=3)
        for room in self.rooms:
            px, py = pixel(room.x, room.y)
            draw.ellipse(
                (px - 5, py - 5, px + 5, py + 5), fill=(255, 176, 0)
            )
            draw.text((px + 7, py - 6), room.name, fill=(255, 255, 255))
        if pose:
            x, y, _yaw = pose
            px, py = pixel(x, y)
            draw.ellipse((px - 6, py - 6, px + 6, py + 6), fill=(230, 50, 50))
            draw.line((px, py, px + 14, py), fill=(230, 50, 50), width=2)
        self.photo = ImageTk.PhotoImage(shown)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)

    def _load_names(self, house: str) -> None:
        from arv_explore import naming

        project = ROOT / "maps" / "labels" / f"{house}.json"
        if not project.exists():
            self.rooms = []
            return
        try:
            self.rooms = list(naming.load_labels(project).rooms)
        except Exception as exc:  # noqa: BLE001
            self.rooms = []
            self.write_console(f"[nombres] no pude cargar {project.name}: {exc}")

    def _save_names(self) -> None:
        from arv_explore import naming

        house = self._house()
        map_path = ROOT / "maps" / f"{house}_explored.yaml"
        labels = naming.LabelSet(
            house=house,
            map_yaml=str(map_path),
            rooms=list(self.rooms),
            start_world=self._start_world(house),
        )
        naming.save_labels(labels, ROOT / "maps" / "labels" / f"{house}.json")
        naming.save(
            labels,
            site_path=ROOT / "sites" / f"site_{house}_nombres.yaml",
            cortex_path=ROOT / "cortex" / "configs" / f"site_{house}_nombres.json",
            map_path=map_path,
        )
        self.status.set(f"{len(self.rooms)} lugares guardados")

    @staticmethod
    def _start_world(house: str) -> tuple[float, float, float] | None:
        import yaml

        for site in (ROOT / "sites" / f"site_{house}.yaml",):
            if not site.exists():
                continue
            try:
                data = yaml.safe_load(site.read_text(encoding="utf-8")) or {}
            except (OSError, yaml.YAMLError):
                continue
            start = data.get("start_world")
            if isinstance(start, (list, tuple)) and len(start) >= 2:
                return (
                    float(start[0]),
                    float(start[1]),
                    float(start[2]) if len(start) > 2 else 0.0,
                )
        return None

    def _on_map_click(self, event) -> None:
        """In naming mode, a click marks one room and saves the site."""
        if not self.naming:
            return
        if self._view is None or self._grid is None:
            self.status.set("Cargá un mapa explorado antes de nombrar")
            return
        from tkinter import messagebox, simpledialog

        from arv_explore.labeler import safe_point
        from arv_explore.naming import NamingError, RoomLabel

        origin_x, origin_y, resolution, height, scale = self._view
        x = origin_x + (event.x / scale) * resolution
        y = origin_y + (height - event.y / scale) * resolution
        point, reason = safe_point(self._grid, x, y)
        if point is None:
            messagebox.showwarning("Punto inválido", reason or "elegí otro punto")
            return
        name = simpledialog.askstring(
            "Nombrar habitación",
            "¿Cómo se llama este lugar?",
            parent=self.window,
        )
        if not name or not name.strip():
            return
        self.rooms.append(RoomLabel(name.strip(), point[0], point[1], 0.0))
        try:
            self._save_names()
        except NamingError as error:
            self.rooms.pop()
            messagebox.showerror("Nombre inválido", str(error))
        except Exception as error:  # noqa: BLE001
            self.rooms.pop()
            messagebox.showerror("No pude guardar", str(error))
        if self._static_map is not None:
            self._render(*self._static_map)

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
        _map, path, pose, _nearest, _skill, _exploration, _version = (
            self.bridge.snapshot()
            if self.bridge
            else (None, [], None, None, "", None, 0)
        )
        self._render(image, info.origin.position.x, info.origin.position.y, info.resolution, pose, path)

    # -------------------------------------------------------------- helpers
    def write_console(self, text: str) -> None:
        self.console.configure(state="normal")
        self.console.insert("end", text + "\n")
        self.console.see("end")
        self.console.configure(state="disabled")

    def _poll(self) -> None:
        # One exception here must never kill the redraw loop: the finally
        # reschedules it and the console shows what failed.
        try:
            self._poll_once()
        except Exception as exc:  # noqa: BLE001
            import traceback

            self.write_console(f"[gui] error dibujando el mapa: {exc}")
            self.write_console(traceback.format_exc())
            self.status.set(f"Error en la interfaz: {exc}")
        finally:
            try:
                self.window.after(150, self._poll)
            except Exception:  # noqa: BLE001 - window already destroyed
                pass

    def _poll_once(self) -> None:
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
            msg, path, pose, nearest, skill, exploration, map_version = (
                self.bridge.snapshot()
            )
            info = ""
            if exploration:
                stats = exploration.get("stats") or {}
                info = "Mapeo: {state} · {m2} m² libres · {frontiers} fronteras · {reason}".format(
                    state=exploration.get("state", "?"),
                    m2=stats.get("known_free_m2", "?"),
                    frontiers=stats.get("frontiers", "?"),
                    reason=exploration.get("reason", ""),
                )
            if msg is not None:
                # A counter increments on every /map message; the header stamp
                # can stay constant and froze the view.
                key = (map_version, pose)
                if key != self._map_key:
                    self._map_key = key
                    self._draw_live_map(msg)
                    self._map_meta_text = (
                        f"mapa {msg.info.width}×{msg.info.height}"
                        f" · {time.strftime('%H:%M:%S')}"
                    )
                info = (info + " · " if info else "") + self._map_meta_text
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
            self.map_info.set(info or "Sin /map todavía")
        if self.process is not None and self.process.poll() is not None:
            code = self.process.returncode
            self.status.set("Listo" if code == 0 else f"Proceso terminado (código {code})")
            self.process = None
            self._load_preloaded_map()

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
        # RViz is the live map view (same rendering as the lab guide); the app
        # stays as the control panel. The flow opens it after its own cleanup.
        self._run("explore", self._house(), "--rviz", "--timeout=1800")

    def label(self) -> None:
        self.naming = not self.naming
        self.label_btn.configure(
            text="2. Terminar de nombrar" if self.naming else "2. Nombrar habitaciones"
        )
        if self.naming:
            self._load_names(self._house())
            if self._static_map is not None:
                self._render(*self._static_map)
            if self.rooms:
                self.status.set(
                    f"Modo nombres: {len(self.rooms)} lugares; clic para agregar otro"
                )
            else:
                self.status.set("Modo nombres: clic en cada habitación del mapa")
        else:
            self.status.set(f"{len(self.rooms)} lugares nombrados")
            self._load_preloaded_map()

    def navigate(self) -> None:
        self._run("navigate", self._house(), "--rviz")

    def patrol(self) -> None:
        self._run("patrol", self._house(), "1")

    def stop(self, quiet: bool = False) -> None:
        # Kill the flow this app launched (its own process group) and then the
        # whole ARV stack. Killing only `ros2 run ...` left the actual explore
        # executable alive, which is why "Deteniendo backend" never stopped it.
        if self.process is not None and self.process.poll() is None:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            self.process = None
        result = subprocess.run(
            ["bash", str(ROOT / "scripts" / "arv_kill.sh")],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        if self.bridge is not None:
            self.bridge.clear_map()
        self._map_key = None
        if not quiet:
            self._load_preloaded_map()
        if result.returncode == 0:
            self.status.set("Backend detenido")
        else:
            self.status.set("Quedaron procesos vivos; corré scripts/arv_kill.sh")

    def reset_all(self) -> None:
        """Stop everything and delete the explored map and names of this house."""
        from tkinter import messagebox

        house = self._house()
        if not messagebox.askyesno(
            "Empezar de cero",
            "Se detiene todo y se borran el mapa explorado, el sitio nombrado "
            f"y el proyecto de nombres de {house}.\n\n¿Seguir?",
        ):
            return
        self.stop(quiet=True)
        for path in (
            ROOT / "maps" / f"{house}_explored.yaml",
            ROOT / "maps" / f"{house}_explored.pgm",
            ROOT / "maps" / f"{house}_explored.ready",
            ROOT / "sites" / f"site_{house}_nombres.yaml",
            ROOT / "cortex" / "configs" / f"site_{house}_nombres.json",
            ROOT / "maps" / "labels" / f"{house}.json",
        ):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        self._load_preloaded_map()
        self.status.set("Listo para empezar de cero: elegí Explorar")

    def open_rviz(self) -> None:
        """Open RViz with the ARV config on the same ROS domain."""
        if (
            subprocess.run(
                ["pgrep", "-f", "rviz2.*arv.rviz"], capture_output=True
            ).returncode
            == 0
        ):
            self.status.set("RViz ya está abierto")
            return
        config = (
            ROOT
            / "install"
            / "arv_bringup"
            / "share"
            / "arv_bringup"
            / "rviz"
            / "arv.rviz"
        )
        if not config.exists():
            config = ROOT / "src" / "arv_bringup" / "rviz" / "arv.rviz"
        env = dict(os.environ)
        env.setdefault("ROS_DOMAIN_ID", "47")
        try:
            subprocess.Popen(
                [
                    "rviz2",
                    "-d",
                    str(config),
                    "--ros-args",
                    "-p",
                    "use_sim_time:=true",
                ],
                cwd=str(ROOT),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.status.set("RViz abierto: /map, /scan, TF y /arv/route")
        except OSError as exc:
            self.status.set(f"No pude abrir RViz: {exc}")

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
