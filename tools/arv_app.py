#!/usr/bin/env python3
"""ARV Studio: a small control panel for the complete map flow.

Buttons run the same shell flow used from a terminal:
explore (unknown house) -> label rooms -> navigate on the explored map ->
patrol every named room. RViz is opened by the flow for the live map.

Usage:
  python3 tools/arv_app.py
"""

from __future__ import annotations

import os
import queue
import subprocess
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLOW = ROOT / "scripts" / "arv_flow.sh"
HOUSE = "msd-040a1411-piso-compacto"


class App:
    def __init__(self) -> None:
        import tkinter as tk
        from tkinter import ttk

        self.tk = tk
        self.window = tk.Tk()
        self.window.title("ARV Studio — explorar, nombrar, navegar")
        self.window.geometry("900x560")
        self.queue: queue.Queue[str] = queue.Queue()
        self.process: subprocess.Popen[str] | None = None
        self.reader: threading.Thread | None = None
        self.status = tk.StringVar(value="Listo")

        header = ttk.Frame(self.window, padding=8)
        header.pack(fill="x")
        ttk.Label(header, text="Casa:").pack(side="left")
        self.house = tk.StringVar(value=HOUSE)
        ttk.Entry(header, textvariable=self.house, width=42).pack(side="left", padx=6)
        ttk.Label(header, text="timeout exploración [s]:").pack(side="left", padx=(16, 0))
        self.timeout = tk.StringVar(value="1800")
        ttk.Entry(header, textvariable=self.timeout, width=8).pack(side="left", padx=4)

        buttons = ttk.Frame(self.window, padding=(8, 0))
        buttons.pack(fill="x", pady=6)
        specs = (
            ("1. Explorar y mapear", self.explore),
            ("2. Nombrar habitaciones", self.label),
            ("3. Navegar en el mapa", self.navigate),
            ("4. Patrullar toda la casa", self.patrol),
            ("Flujo completo", self.all),
            ("RViz", self.rviz),
            ("Detener", self.stop),
        )
        for text, command in specs:
            ttk.Button(buttons, text=text, command=command).pack(side="left", padx=3)

        ttk.Label(self.window, textvariable=self.status, padding=(8, 2)).pack(fill="x")
        self.log = tk.Text(self.window, height=26, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.window.after(100, self._poll)

    # ------------------------------------------------------------------ ui
    def write(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _poll(self) -> None:
        while True:
            try:
                text = self.queue.get_nowait()
            except queue.Empty:
                break
            self.write(text)
        if self.process is not None and self.process.poll() is not None:
            code = self.process.returncode
            self.status.set("Proceso terminado" + ("" if code == 0 else f" (código {code})"))
            self.process = None
        self.window.after(100, self._poll)

    # -------------------------------------------------------------- actions
    def _run(self, *args: str) -> None:
        if self.process is not None and self.process.poll() is None:
            self.status.set("Hay un proceso en marcha; esperá o presioná Detener")
            return
        command = ["bash", str(FLOW), *args]
        self.write(f"\n$ {' '.join(command)}\n")
        self.status.set(f"Ejecutando: {' '.join(args)}")
        env = dict(os.environ)
        env.setdefault("PYTHONUNBUFFERED", "1")
        self.process = subprocess.Popen(
            command,
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        assert self.process.stdout is not None
        self.reader = threading.Thread(
            target=self._read, args=(self.process.stdout,), daemon=True
        )
        self.reader.start()

    def _read(self, stream) -> None:
        for line in stream:
            self.queue.put(line)

    def _house(self) -> str:
        return self.house.get().strip() or HOUSE

    def explore(self) -> None:
        self._run("explore", self._house(), f"--timeout={self.timeout.get().strip() or '1800'}")

    def label(self) -> None:
        self._run("label", self._house())

    def navigate(self) -> None:
        self._run("navigate", self._house())

    def patrol(self) -> None:
        self._run("patrol", self._house(), "1")

    def all(self) -> None:
        self._run("all", self._house(), f"--timeout={self.timeout.get().strip() or '1800'}")

    def rviz(self) -> None:
        config = ROOT / "install" / "arv_bringup" / "share" / "arv_bringup" / "rviz" / "arv.rviz"
        if not config.exists():
            config = ROOT / "src" / "arv_bringup" / "rviz" / "arv.rviz"
        command = (
            "source /opt/ros/lyrical/setup.zsh >/dev/null 2>&1; "
            "source install/setup.zsh >/dev/null 2>&1; "
            f"rviz2 -d '{config}' --ros-args -p use_sim_time:=true"
        )
        subprocess.Popen(
            ["bash", "-lc", command],
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.status.set("RViz abierto")

    def stop(self) -> None:
        subprocess.Popen(
            ["bash", str(FLOW), "stop"],
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.status.set("Deteniendo simulación y nodos")

    def run(self) -> None:
        self.window.mainloop()


def main() -> None:
    if not FLOW.exists():
        raise SystemExit(f"flow not found: {FLOW}")
    App().run()


if __name__ == "__main__":
    main()
