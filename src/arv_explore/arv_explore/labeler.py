"""Interactive room labelling on the explored map, plus a headless exporter.

The GUI is a thin layer over :mod:`arv_explore.naming`: the user clicks a room
on the map, types the name they use at home (``baño 2``, ``hab 1``, ``cocina``),
and the tool writes both the ARV site and the CORTEX vocabulary. The headless
mode exists so the same contract can be tested and generated in CI.

Tkinter and Pillow are imported lazily: the headless path only needs the pure
Python modules and can run on a ROS machine without a display.
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from typing import Iterable

from arv_explore.frontier import Grid, segment_rooms
from arv_explore.naming import (
    LabelSet,
    NamingError,
    RoomLabel,
    canonical_id,
    load_labels,
    room_aliases,
    save_labels,
    save_site,
    validate,
)

SAFE_CLEARANCE_M = 0.25
INVALID_POINT_MESSAGE = "ese punto está en pared/mueble/desconocido"

COMMON_NAMES = (
    "cocina",
    "sala",
    "comedor",
    "baño 1",
    "baño 2",
    "habitación 1",
    "habitación 2",
    "habitación 3",
    "corredor",
    "entrada",
    "patio",
    "oficina",
    "depósito",
    "lavandería",
    "garaje",
)

# Display colours for the ROS map values (0 occupied, 100 occupied in the
# internal convention; unknown is -1).
_COLORS = {
    -1: (205, 205, 205),
    0: (255, 255, 255),
    100: (32, 32, 32),
}


def _colorized_pixels(grid: Grid) -> list[tuple[int, int, int]]:
    """RGB pixels for the map, row 0 = top of the image."""
    pixels: list[tuple[int, int, int]] = []
    for image_row in range(grid.height):
        j = grid.height - 1 - image_row
        for i in range(grid.width):
            pixels.append(_COLORS.get(grid.data[j * grid.width + i], (128, 128, 128)))
    return pixels


def map_image(grid: Grid):
    """Pillow image of the occupancy map (imported lazily)."""
    from PIL import Image

    image = Image.new("RGB", (grid.width, grid.height))
    image.putdata(_colorized_pixels(grid))
    return image


def world_to_image(grid: Grid, x: float, y: float) -> tuple[float, float]:
    """World metres to image pixels (top-left origin, y down)."""
    column = (x - grid.origin_x) / grid.resolution
    row = (grid.origin_y + grid.height * grid.resolution - y) / grid.resolution
    return (column, row)


def image_to_world(grid: Grid, column: float, row: float) -> tuple[float, float]:
    x = grid.origin_x + column * grid.resolution
    y = grid.origin_y + (grid.height - row) * grid.resolution
    return (x, y)


def _safe_margin(grid: Grid) -> int:
    return max(1, math.ceil(SAFE_CLEARANCE_M / grid.resolution))


def safe_point(
    grid: Grid,
    x: float,
    y: float,
    *,
    max_snap_m: float = 0.15,
) -> tuple[tuple[float, float] | None, str]:
    """Validate a click as a legal waypoint.

    The point must be known free and keep 0.25 m (5 cells at 0.05) of
    clearance, so the robot never gets a goal inside a wall, furniture or
    unknown space. A click may snap at most 0.15 m to account for pixel
    quantisation; otherwise it is rejected and the user must choose again.
    """
    if not (grid.in_bounds(*grid.world_to_cell(x, y))):
        return None, "ese punto está fuera del mapa explorado"
    cell = grid.world_to_cell(x, y)
    if not grid.is_free(*cell):
        return None, INVALID_POINT_MESSAGE
    margin = _safe_margin(grid)
    if grid.is_clear(*cell, margin):
        return grid.cell_to_world(*cell), ""
    radius = max(1, math.ceil(max_snap_m / grid.resolution))
    snapped = grid.nearest_clear(*cell, radius=radius, margin=margin)
    if snapped is None:
        return None, INVALID_POINT_MESSAGE
    snapped_x, snapped_y = grid.cell_to_world(*snapped)
    if math.hypot(snapped_x - x, snapped_y - y) > max_snap_m + 1e-9:
        return None, INVALID_POINT_MESSAGE
    return (snapped_x, snapped_y), ""


def validate_room_points(grid: Grid, labels: LabelSet) -> None:
    """Raise ``NamingError`` for any waypoint outside known free space."""
    for room in labels.rooms:
        point, reason = safe_point(grid, room.x, room.y)
        if point is None:
            raise NamingError(f"{room.name}: {reason}")


def render_preview(
    grid: Grid,
    labels: LabelSet,
    output: str | Path,
    *,
    scale: int = 3,
) -> Path:
    """Write a PNG with the map and the labelled rooms (headless evidence)."""
    from PIL import Image, ImageDraw

    image = map_image(grid)
    image = image.resize(
        (grid.width * scale, grid.height * scale), resample=Image.NEAREST
    )
    draw = ImageDraw.Draw(image)
    for room in labels.rooms:
        column, row = world_to_image(grid, room.x, room.y)
        cx, cy = column * scale, row * scale
        radius = max(4, scale * 2)
        draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            fill=(220, 40, 40),
            outline=(255, 255, 255),
        )
        text = f"{room.name} ({room.x:.2f}, {room.y:.2f})"
        draw.text((cx + radius + 3, cy - radius), text, fill=(20, 20, 20))
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output)
    return output


def _resolve_defaults(repo_root: Path, map_yaml: Path, house: str | None) -> tuple[str, Path, Path, Path]:
    stem = map_yaml.stem
    if stem.endswith("_explored"):
        stem = stem[: -len("_explored")]
    name = house or stem
    site_path = repo_root / "sites" / f"site_{name}.yaml"
    cortex_path = repo_root / "cortex" / "configs" / f"site_{name}.json"
    project_path = repo_root / "maps" / "labels" / f"{name}.json"
    return name, site_path, cortex_path, project_path


def _fill_suggestions(grid: Grid, labels: LabelSet, max_suggestions: int = 12) -> list[tuple[float, float]]:
    """Room centres suggested by free-space segmentation."""
    centres = [(region.centroid[0], region.centroid[1]) for region in segment_rooms(grid)]
    # Do not propose a point the user already labelled.
    remaining = []
    for x, y in centres:
        if any(math.hypot(room.x - x, room.y - y) < 0.45 for room in labels.rooms):
            continue
        remaining.append((x, y))
    return remaining[:max_suggestions]


class LabelApp:
    """Tkinter application; instantiated only when a display is available."""

    def __init__(self, grid: Grid, labels: LabelSet, map_path: Path, device: dict) -> None:
        import tkinter as tk
        from tkinter import ttk

        self.tk = tk
        self.ttk = ttk
        self.grid = grid
        self.labels = labels
        self.map_path = map_path
        self.device = device
        self.suggestions = _fill_suggestions(grid, labels)
        self.selected = -1
        self.scale = 1.0
        self.offset = (0.0, 0.0)

        self.root = tk.Tk()
        self.root.title("ARV — nombrar habitaciones")
        self.root.geometry("1100x760")
        self.canvas = tk.Canvas(self.root, background="#303030", highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<Button-1>", self._on_click)
        self._image = None
        self._base_image = None

        panel = ttk.Frame(self.root, padding=10)
        panel.pack(side="right", fill="y")
        ttk.Label(panel, text="Lugares de la casa", font=("TkDefaultFont", 12, "bold")).pack(anchor="w")
        ttk.Label(
            panel,
            text="Clic en el mapa para marcar un lugar.\nEscribe el nombre como lo dices en casa.",
            wraplength=280,
        ).pack(anchor="w", pady=(0, 8))
        self.listbox = tk.Listbox(panel, height=16, width=36, exportselection=False)
        self.listbox.pack(fill="x")
        self.listbox.bind("<<ListboxSelect>>", self._on_select)

        buttons = ttk.Frame(panel)
        buttons.pack(fill="x", pady=6)
        ttk.Button(buttons, text="Editar", command=self._edit_selected).pack(side="left")
        ttk.Button(buttons, text="Eliminar", command=self._delete_selected).pack(side="left", padx=4)
        ttk.Button(buttons, text="Sugerencias", command=self._toggle_suggestions).pack(side="left")

        ttk.Separator(panel).pack(fill="x", pady=8)
        ttk.Label(panel, text="Salida", font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        self.output_label = ttk.Label(
            panel,
            text=f"{self.device['site']}\n{self.device['cortex']}",
            wraplength=280,
            foreground="#555555",
        )
        self.output_label.pack(anchor="w", pady=(0, 4))
        ttk.Button(panel, text="Guardar sitio + CORTEX", command=self._save).pack(fill="x")
        ttk.Button(panel, text="Guardar proyecto", command=self._save_project).pack(fill="x", pady=4)
        ttk.Button(panel, text="Cargar proyecto", command=self._load_project).pack(fill="x")
        self.status = ttk.Label(panel, text="", wraplength=280, foreground="#1a6b1a")
        self.status.pack(anchor="w", pady=8)

        self._redraw()
        self._refresh_list()

    # ------------------------------------------------------------------ view
    def _on_resize(self, _event=None) -> None:
        self._redraw()

    def _redraw(self) -> None:
        from PIL import ImageTk

        width = max(200, self.canvas.winfo_width())
        height = max(200, self.canvas.winfo_height())
        if self._base_image is None:
            self._base_image = map_image(self.grid)
        image_width, image_height = self._base_image.size
        self.scale = min((width - 20) / image_width, (height - 20) / image_height)
        self.scale = max(0.2, self.scale)
        draw_width = max(1, int(image_width * self.scale))
        draw_height = max(1, int(image_height * self.scale))
        resized = self._base_image.resize((draw_width, draw_height))
        self._image = ImageTk.PhotoImage(resized)
        self.offset = ((width - draw_width) / 2.0, (height - draw_height) / 2.0)
        self.canvas.delete("all")
        self.canvas.create_image(*self.offset, anchor="nw", image=self._image)
        self._draw_suggestions()
        for index, room in enumerate(self.labels.rooms):
            self._draw_room(room, index)
        self.canvas.create_text(
            10,
            10,
            anchor="nw",
            text="Clic: marcar lugar · arrastra la ventana para ampliar",
            fill="#f0f0f0",
        )

    def _world_to_canvas(self, x: float, y: float) -> tuple[float, float]:
        column, row = world_to_image(self.grid, x, y)
        return (
            self.offset[0] + column * self.scale,
            self.offset[1] + row * self.scale,
        )

    def _canvas_to_world(self, x: float, y: float) -> tuple[float, float]:
        column = (x - self.offset[0]) / self.scale
        row = (y - self.offset[1]) / self.scale
        return image_to_world(self.grid, column, row)

    def _draw_room(self, room: RoomLabel, index: int) -> None:
        cx, cy = self._world_to_canvas(room.x, room.y)
        selected = index == self.selected
        colour = "#ffdd33" if selected else "#d62828"
        radius = 7 if selected else 5
        self.canvas.create_oval(
            cx - radius, cy - radius, cx + radius, cy + radius,
            fill=colour, outline="white", width=2,
            tags=("room", str(index)),
        )
        self.canvas.create_text(
            cx + 8,
            cy - 8,
            anchor="w",
            text=f"{room.name}",
            fill="#111111",
            font=("TkDefaultFont", 10, "bold"),
        )

    def _draw_suggestions(self) -> None:
        for number, (x, y) in enumerate(self.suggestions, start=1):
            cx, cy = self._world_to_canvas(x, y)
            radius = 0.35 / self.grid.resolution * self.scale
            self.canvas.create_oval(
                cx - radius, cy - radius, cx + radius, cy + radius,
                outline="#1d6fb8", width=1, dash=(3, 3),
            )
            self.canvas.create_text(
                cx, cy, text=f"S{number}", fill="#1d6fb8",
                font=("TkDefaultFont", 8),
            )

    # ---------------------------------------------------------------- model
    def _refresh_list(self) -> None:
        self.listbox.delete(0, "end")
        for room in self.labels.rooms:
            self.listbox.insert("end", f"{room.name}  ({room.x:.2f}, {room.y:.2f})")
        if 0 <= self.selected < len(self.labels.rooms):
            self.listbox.selection_set(self.selected)
        self.status.configure(text=f"{len(self.labels.rooms)} lugares marcados")

    def _on_select(self, _event=None) -> None:
        selection = self.listbox.curselection()
        if selection:
            self.selected = int(selection[0])
            self._redraw()

    def _on_click(self, event) -> None:
        # Clicking an existing marker selects it.
        for index, room in enumerate(self.labels.rooms):
            cx, cy = self._world_to_canvas(room.x, room.y)
            if math.hypot(cx - event.x, cy - event.y) <= 10:
                self.selected = index
                self._refresh_list()
                self._redraw()
                return
        x, y = self._canvas_to_world(event.x, event.y)
        for index, room in enumerate(self.labels.rooms):
            if math.hypot(room.x - x, room.y - y) <= 0.35:
                self.selected = index
                self._refresh_list()
                self._redraw()
                return
        snapped = snap_to_free(self.grid, x, y)
        if snapped is None:
            self.status.configure(text="Ese punto no está en una zona libre del mapa.")
            return
        result = RoomDialog(
            self.root,
            self.labels.rooms,
            room=None,
        ).result
        if result is None:
            return
        self.labels.rooms.append(
            RoomLabel(result.name, snapped[0], snapped[1], result.yaw, result.aliases)
        )
        self.selected = len(self.labels.rooms) - 1
        self.suggestions = _fill_suggestions(self.grid, self.labels)
        self._refresh_list()
        self._redraw()

    def _edit_selected(self) -> None:
        if not (0 <= self.selected < len(self.labels.rooms)):
            return
        room = self.labels.rooms[self.selected]
        others = [
            other for index, other in enumerate(self.labels.rooms) if index != self.selected
        ]
        result = RoomDialog(self.root, others, room=room).result
        if result is None:
            return
        self.labels.rooms[self.selected] = RoomLabel(
            result.name, room.x, room.y, result.yaw, result.aliases
        )
        self._refresh_list()
        self._redraw()

    def _delete_selected(self) -> None:
        if not (0 <= self.selected < len(self.labels.rooms)):
            return
        from tkinter import messagebox

        if not messagebox.askyesno("Eliminar", f"¿Quitar {self.labels.rooms[self.selected].name}?"):
            return
        del self.labels.rooms[self.selected]
        self.selected = -1
        self.suggestions = _fill_suggestions(self.grid, self.labels)
        self._refresh_list()
        self._redraw()

    def _toggle_suggestions(self) -> None:
        self.suggestions = [] if self.suggestions else _fill_suggestions(self.grid, self.labels)
        self._redraw()

    def _save(self) -> None:
        from tkinter import messagebox

        try:
            validate(self.labels)
        except NamingError as error:
            messagebox.showerror("Nombres incompletos", str(error))
            return
        site_path = Path(self.device["site"])
        cortex_path = Path(self.device["cortex"])
        if site_path.exists() and not messagebox.askyesno(
            "Sobrescribir", f"{site_path} ya existe. ¿Reemplazarlo?"
        ):
            return
        try:
            validate_room_points(self.grid, self.labels)
            save_site(self.labels, site_path=site_path, map_path=self.map_path)
            export_cortex(
                Path(self.device["repo_root"]), site_path, cortex_path
            )
            save_labels(self.labels, self.device["project"])
            render_preview(
                self.grid,
                self.labels,
                Path(self.device["project"]).with_suffix(".png"),
            )
        except (NamingError, OSError) as error:
            messagebox.showerror("No se pudo guardar", str(error))
            return
        self.status.configure(text=f"Guardado en {site_path}")
        messagebox.showinfo(
            "Listo",
            f"Sitio: {site_path}\nCORTEX: {cortex_path}\n\n"
            "El robot ya puede resolver estos nombres sin reentrenar.",
        )

    def _save_project(self) -> None:
        save_labels(self.labels, self.device["project"])
        self.status.configure(text=f"Proyecto guardado en {self.device['project']}")

    def _load_project(self) -> None:
        from tkinter import filedialog, messagebox

        path = filedialog.askopenfilename(
            initialdir=str(Path(self.device["project"]).parent),
            filetypes=[("Etiquetas", "*.json")],
        )
        if not path:
            return
        try:
            labels = load_labels(path)
            validate(labels)
        except (NamingError, OSError, ValueError) as error:
            messagebox.showerror("Proyecto inválido", str(error))
            return
        self.labels.rooms = labels.rooms
        self.labels.start = labels.start
        self.labels.start_world = labels.start_world
        self.selected = -1
        self.suggestions = _fill_suggestions(self.grid, self.labels)
        self._refresh_list()
        self._redraw()

    def run(self) -> None:
        self.root.mainloop()


class RoomDialog:
    """Modal name editor; validates against the rooms already labelled."""

    def __init__(self, parent, rooms: Iterable[RoomLabel], room: RoomLabel | None) -> None:
        import tkinter as tk
        from tkinter import messagebox, ttk

        self.result: RoomLabel | None = None
        self.rooms = list(rooms)
        self.window = tk.Toplevel(parent)
        self.window.title("Editar lugar" if room else "Nuevo lugar")
        self.window.transient(parent)
        self.window.grab_set()
        self.window.resizable(False, False)
        frame = ttk.Frame(self.window, padding=12)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Nombre del lugar").grid(row=0, column=0, sticky="w")
        self.name_var = tk.StringVar(value=room.name if room else "")
        name_entry = ttk.Combobox(frame, textvariable=self.name_var, values=COMMON_NAMES, width=30)
        name_entry.grid(row=1, column=0, columnspan=2, sticky="we", pady=(0, 8))
        name_entry.focus_set()
        self.id_label = ttk.Label(frame, text="", foreground="#555555")
        self.id_label.grid(row=2, column=0, columnspan=2, sticky="w")

        ttk.Label(frame, text="Alias extra (separados por coma)").grid(row=3, column=0, sticky="w", pady=(8, 0))
        self.alias_var = tk.StringVar(value=", ".join(room.aliases) if room else "")
        ttk.Entry(frame, textvariable=self.alias_var, width=40).grid(
            row=4, column=0, columnspan=2, sticky="we"
        )
        self.preview = ttk.Label(frame, text="", wraplength=360, foreground="#1d4f91")
        self.preview.grid(row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))

        ttk.Label(frame, text="Orientación (rad)").grid(row=6, column=0, sticky="w", pady=(8, 0))
        self.yaw_var = tk.StringVar(value=f"{room.yaw if room else 0.0:.2f}")
        ttk.Entry(frame, textvariable=self.yaw_var, width=8).grid(row=7, column=0, sticky="w")

        buttons = ttk.Frame(frame)
        buttons.grid(row=8, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="Cancelar", command=self.window.destroy).pack(side="right")
        ttk.Button(buttons, text="Aceptar", command=self._accept).pack(side="right", padx=6)
        self.name_var.trace_add("write", lambda *_: self._update_preview(self.rooms))
        self._update_preview(self.rooms)
        self.window.wait_window()

    def _update_preview(self, rooms: Iterable[RoomLabel]) -> None:
        name = self.name_var.get().strip()
        if not name:
            self.id_label.configure(text="")
            self.preview.configure(text="")
            return
        self.id_label.configure(text=f"id: {canonical_id(name)}")
        candidate = RoomLabel(name, 0.0, 0.0, 0.0)
        try:
            aliases = room_aliases(candidate, [*rooms, candidate])
        except Exception:  # noqa: BLE001 - preview must never block typing
            aliases = []
        shown = aliases[:8]
        self.preview.configure(text="Alias: " + ", ".join(shown) + ("…" if len(aliases) > 8 else ""))

    def _accept(self) -> None:
        from tkinter import messagebox

        name = self.name_var.get().strip()
        if not name:
            messagebox.showerror("Falta el nombre", "Escribe cómo se llama este lugar.")
            return
        try:
            yaw = float(self.yaw_var.get().replace(",", "."))
        except ValueError:
            messagebox.showerror("Orientación inválida", "La orientación debe ser un número en radianes.")
            return
        extra = tuple(
            alias.strip() for alias in self.alias_var.get().split(",") if alias.strip()
        )
        candidate = RoomLabel(name, 0.0, 0.0, yaw, extra)
        try:
            validate(
                LabelSet(
                    house="casa",
                    map_yaml="map.yaml",
                    rooms=[*self.rooms, candidate],
                )
            )
        except NamingError as error:
            messagebox.showerror("Nombre ambiguo", str(error))
            return
        self.result = candidate
        self.window.destroy()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def export_cortex(repo_root: Path, site_path: Path, cortex_path: Path) -> Path:
    """Call the single CORTEX exporter used by the rest of the repository."""
    import importlib.util

    script = repo_root / "tools" / "site_to_cortex.py"
    if not script.exists():
        raise NamingError(f"CORTEX exporter not found: {script}")
    spec = importlib.util.spec_from_file_location("arv_site_to_cortex", script)
    if spec is None or spec.loader is None:
        raise NamingError(f"cannot load CORTEX exporter: {script}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.export(site_path, output=cortex_path)


def find_repo_root(start: Path | None = None) -> Path:
    here = (start or Path.cwd()).resolve()
    for candidate in (here, *here.parents):
        if (candidate / "sites").is_dir() and (candidate / "src" / "arv_explore").is_dir():
            return candidate
    return here


def _load_map(path: Path) -> Grid:
    return Grid.from_yaml(path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Name the explored rooms on a map and export ARV + CORTEX."
    )
    parser.add_argument("--map", default="", help="explored map YAML")
    parser.add_argument("--house", default="", help="house id (default: map stem)")
    parser.add_argument("--site", default="", help="output ARV site YAML")
    parser.add_argument("--cortex", default="", help="output CORTEX JSON")
    parser.add_argument("--project", default="", help="label project JSON (saved automatically)")
    parser.add_argument("--labels-in", default="", help="headless: read labels from this JSON")
    parser.add_argument("--preview", default="", help="headless: write a labelled PNG")
    parser.add_argument(
        "--start-world",
        default="",
        help="Gazebo spawn pose of the robot as x,y[,yaw] (written to the site)",
    )
    parser.add_argument("--headless", action="store_true", help="export without opening a window")
    parser.add_argument("--repo-root", default="", help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo_root = Path(args.repo_root) if args.repo_root else find_repo_root()

    if args.labels_in:
        labels = load_labels(args.labels_in)
        map_path = Path(args.map) if args.map else Path(labels.map_yaml)
        if not map_path.is_absolute():
            map_path = (repo_root / map_path).resolve()
        labels.map_yaml = str(map_path)
    else:
        if not args.map:
            print("error: --map is required when there is no --labels-in", file=sys.stderr)
            return 2
        map_path = Path(args.map)
        if not map_path.is_absolute():
            map_path = (repo_root / map_path).resolve()
        if not map_path.exists():
            print(f"error: map not found: {map_path}", file=sys.stderr)
            return 2
        labels = LabelSet(house="", map_yaml=str(map_path), rooms=[])

    house, site_path, cortex_path, project_path = _resolve_defaults(
        repo_root, map_path, args.house or labels.house or None
    )
    labels.house = house
    labels.map_yaml = str(map_path)
    device = {
        "site": Path(args.site) if args.site else site_path,
        "cortex": Path(args.cortex) if args.cortex else cortex_path,
        "project": Path(args.project) if args.project else project_path,
        "repo_root": str(repo_root),
    }
    # Keep the Gazebo spawn pose of the house: the robot arrived at that
    # entrance and the generated site must not move it to the world origin.
    if labels.start_world is None:
        candidates = [device["site"], repo_root / "sites" / f"site_{house}.yaml"]
        for candidate in candidates:
            if not candidate.exists():
                continue
            try:
                import yaml

                previous = yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
                raw_start = previous.get("start_world")
                if isinstance(raw_start, (list, tuple)) and len(raw_start) >= 2:
                    labels.start_world = (
                        float(raw_start[0]),
                        float(raw_start[1]),
                        float(raw_start[2]) if len(raw_start) > 2 else 0.0,
                    )
                    break
            except (OSError, ValueError, TypeError):
                continue
    if args.start_world:
        values = [
            float(part)
            for part in args.start_world.replace(",", " ").split()
            if part.strip()
        ]
        if len(values) not in (2, 3):
            print("error: --start-world expects x,y[,yaw]", file=sys.stderr)
            return 2
        labels.start_world = (
            values[0],
            values[1],
            values[2] if len(values) == 3 else 0.0,
        )
    if args.headless:
        grid = _load_map(map_path)
        validate(labels)
        try:
            validate_room_points(grid, labels)
        except NamingError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        if not args.preview:
            preview = Path(device["project"]).with_suffix(".png")
        else:
            preview = Path(args.preview)
        save_site(labels, site_path=device["site"], map_path=map_path)
        export_cortex(repo_root, device["site"], device["cortex"])
        save_labels(labels, device["project"])
        render_preview(grid, labels, preview)
        print(f"site={device['site']}")
        print(f"cortex={device['cortex']}")
        print(f"labels={device['project']}")
        print(f"preview={preview}")
        return 0

    try:
        import tkinter  # noqa: F401
    except ImportError:
        print(
            "error: tkinter is not available; install python3-tk or use --headless",
            file=sys.stderr,
        )
        return 2
    if not map_path.exists():
        print(f"error: map not found: {map_path}", file=sys.stderr)
        return 2
    grid = _load_map(map_path)
    if device["project"].exists():
        try:
            loaded = load_labels(device["project"])
            labels.rooms = loaded.rooms
        except (OSError, ValueError):
            pass
    app = LabelApp(grid, labels, map_path, device)
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
