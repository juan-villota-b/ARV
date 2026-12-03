"""Room names -> ARV site + CORTEX vocabulary, without ROS or a GUI."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "arv_core"))
sys.path.insert(0, str(ROOT / "src" / "arv_explore"))

from arv_core.site import Site  # noqa: E402
from arv_explore.naming import (  # noqa: E402
    HOME_ALIASES,
    LabelSet,
    NamingError,
    RoomLabel,
    canonical_id,
    cortex_dict,
    load_labels,
    room_aliases,
    save,
    save_labels,
    site_dict,
)


class CanonicalIdTests(unittest.TestCase):
    def test_user_spellings_become_stable_ids(self) -> None:
        cases = {
            "baño 1": "bano_1",
            "Baño 2": "bano_2",
            "bano2": "bano_2",
            "hab 1": "dormitorio_1",
            "Habitación 2": "dormitorio_2",
            "cuarto": "dormitorio_1",
            "dormitorio 3": "dormitorio_3",
            "cocina": "cocina",
            "corredor": "pasillo_1",
            "pasillo": "pasillo_1",
            "sala de estar": "sala_comedor",
            "living": "sala_comedor",
            "comedor": "comedor",
            "cuarto de juguetes": "cuarto_de_juguetes",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(canonical_id(name), expected)


class AliasTests(unittest.TestCase):
    def test_bathroom_synonyms_keep_the_number(self) -> None:
        rooms = [RoomLabel("baño 2", 1.0, 2.0), RoomLabel("baño 1", 0.0, 2.0), RoomLabel("cocina", 3.0, 4.0)]
        aliases = room_aliases(rooms[0], rooms)
        normalized = {alias.casefold() for alias in aliases}
        self.assertIn("baño 2", normalized)
        self.assertIn("aseo 2", normalized)
        self.assertIn("wc 2", normalized)
        # With two bathrooms, a bare "baño" would be ambiguous for the second.
        self.assertNotIn("baño", normalized)

    def test_single_bathroom_accepts_the_generic_word(self) -> None:
        room = RoomLabel("baño", 1.0, 2.0)
        aliases = room_aliases(room, [room])
        self.assertIn("baño", aliases)
        self.assertIn("aseo", aliases)
        self.assertIn("servicio", aliases)
        self.assertIn("bathroom", aliases)

    def test_habitacion_synonyms(self) -> None:
        room = RoomLabel("hab 2", 0.0, 0.0)
        aliases = room_aliases(room, [room])
        for expected in ("habitación 2", "cuarto 2", "dormitorio 2", "pieza 2"):
            self.assertIn(expected, aliases)

    def test_duplicate_id_is_rejected(self) -> None:
        labels = LabelSet(
            house="casa",
            map_yaml="maps/casa.yaml",
            rooms=[RoomLabel("baño 1", 0.0, 0.0), RoomLabel("bano1", 1.0, 1.0)],
        )
        with self.assertRaises(NamingError):
            site_dict(labels)

    def test_lone_second_bathroom_is_rejected(self) -> None:
        labels = LabelSet(
            house="casa",
            map_yaml="maps/casa.yaml",
            rooms=[RoomLabel("baño 2", 1.0, 1.0)],
        )
        with self.assertRaises(NamingError):
            site_dict(labels)

    def test_reserved_home_alias_is_rejected(self) -> None:
        labels = LabelSet(
            house="casa",
            map_yaml="maps/casa.yaml",
            rooms=[RoomLabel("inicio", 0.0, 0.0)],
        )
        with self.assertRaises(NamingError):
            site_dict(labels)


class ExportTests(unittest.TestCase):
    def make_labels(self) -> LabelSet:
        return LabelSet(
            house="casa-prueba",
            map_yaml=str(ROOT / "maps" / "msd-040a1411-piso-compacto_gt.yaml"),
            rooms=[
                RoomLabel("cocina", 1.0, 2.0, 0.0),
                RoomLabel("baño 1", 3.0, 1.0, 1.57),
                RoomLabel("baño 2", 4.0, 1.0, -1.57),
                RoomLabel("habitación 1", 2.0, 4.0),
                RoomLabel("corredor", 2.5, 2.5),
            ],
            start_world=(4.21, 3.74, 0.0),
        )

    def test_site_and_cortex_share_ids_and_aliases(self) -> None:
        labels = self.make_labels()
        site = site_dict(labels, map_path="maps/casa.yaml")
        cortex = cortex_dict(labels)
        self.assertEqual(site["name"], "casa-prueba")
        self.assertEqual(site["start_world"], [4.21, 3.74, 0.0])
        self.assertIn("home", site["waypoints"])
        self.assertEqual(set(site["waypoints"]), {place["id"] for place in cortex["places"]})
        for place in cortex["places"]:
            self.assertEqual(
                place["aliases"], site["waypoints"][place["id"]]["aliases"]
            )
        home_aliases = set(site["waypoints"]["home"]["aliases"])
        self.assertEqual(home_aliases, set(HOME_ALIASES))
        self.assertIn("home", {place["id"] for place in cortex["places"]})

    def test_saved_files_load_and_resolve_user_phrases(self) -> None:
        labels = self.make_labels()
        with tempfile.TemporaryDirectory() as temporary:
            site_path = Path(temporary) / "sites" / "site_casa-prueba.yaml"
            cortex_path = Path(temporary) / "cortex" / "site_casa-prueba.json"
            save(
                labels,
                site_path=site_path,
                cortex_path=cortex_path,
                map_path=ROOT / "maps" / "msd-040a1411-piso-compacto_gt.yaml",
            )
            site = Site.load(site_path)
            self.assertEqual(
                site.map_path().resolve(),
                (ROOT / "maps" / "msd-040a1411-piso-compacto_gt.yaml").resolve(),
            )
            self.assertEqual(site.resolve("ve al baño 2").name, "bano_2")
            self.assertEqual(site.resolve("ve a la cocina").name, "cocina")
            self.assertEqual(site.resolve("la habitación 1").name, "dormitorio_1")
            self.assertEqual(site.resolve("el corredor").name, "pasillo_1")
            self.assertEqual(site.resolve("casa").name, "home")
            self.assertIsNone(site.resolve("ve a la oficina"))
            data = json.loads(cortex_path.read_text(encoding="utf-8"))
            self.assertEqual(len(data["places"]), 6)

    def test_cortex_exporter_and_labeler_share_the_same_vocabulary(self) -> None:
        import importlib.util

        labels = self.make_labels()
        spec = importlib.util.spec_from_file_location(
            "site_to_cortex", ROOT / "tools" / "site_to_cortex.py"
        )
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temporary:
            site_path = Path(temporary) / "site_casa.yaml"
            cortex_path = Path(temporary) / "site_casa.json"
            save(
                labels,
                site_path=site_path,
                cortex_path=cortex_path,
                map_path=ROOT / "maps" / "msd-040a1411-piso-compacto_gt.yaml",
            )
            exported = module.export(site_path, output=cortex_path)
            data = json.loads(Path(exported).read_text(encoding="utf-8"))
        self.assertEqual(
            [place["id"] for place in data["places"]],
            ["home", "cocina", "bano_1", "bano_2", "dormitorio_1", "pasillo_1"],
        )

    def test_json_round_trip_keeps_the_gui_project(self) -> None:
        labels = self.make_labels()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "labels.json"
            save_labels(labels, path)
            restored = load_labels(path)
        self.assertEqual(restored.house, labels.house)
        self.assertEqual([room.name for room in restored.rooms], [room.name for room in labels.rooms])
        self.assertEqual(restored.rooms[1].pose, labels.rooms[1].pose)
        self.assertEqual(restored.start_world, labels.start_world)


if __name__ == "__main__":
    unittest.main()
