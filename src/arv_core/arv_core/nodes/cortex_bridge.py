"""CORTEX bridge node.

Subscribes to raw text (``/arv/text``), calls the isolated CORTEX inference
service, and publishes the validated contract (``/arv/contract``). STOP is
keyword-preempted here and on the task manager, never sent to the model.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import rclpy
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.node import Node
from std_msgs.msg import Empty, String

from arv_core import contract as contract_module
from arv_core import language
from arv_core.cortex_client import CortexClient, CortexError
from arv_core.site import Site, SiteError, normalize_name


STOP_CONTRACT = {
    "contract_version": "1.1.0",
    "status": "accepted",
    "noul": 1.0,
    "n_cmds": 1,
    "relation": None,
    "commands": [
        {
            "skill": "STOP",
            "place": None,
            "places": [],
            "distance_m": None,
            "angle_deg": None,
            "direction": None,
            "standoff_m": None,
            "magnitude": None,
            "condition": "none",
            "target": None,
            "heading": None,
            "repetitions": None,
            "mods": [],
            "conf": 1.0,
        }
    ],
    "model": {"version": "keyword", "target": "preempt"},
}


class CortexBridge(Node):
    def __init__(self) -> None:
        super().__init__("cortex_bridge")
        self.declare_parameter("cortex_host", "127.0.0.1")
        self.declare_parameter("cortex_port", 8765)
        self.declare_parameter("cortex_timeout_s", 3.0)
        self.declare_parameter("text_topic", "/arv/text")
        self.declare_parameter("contract_topic", "/arv/contract")
        self.declare_parameter("stop_topic", "/arv/stop")
        self.declare_parameter("status_topic", "/arv/bridge_status")
        self.declare_parameter("call_model_on_stop", False)
        self.declare_parameter("site_path", "")
        self.declare_parameter("autostart_service", False)
        self.declare_parameter("cortex_python", "")
        self.declare_parameter("cortex_service_script", "")
        self.declare_parameter("cortex_run_dir", "")
        self.declare_parameter("cortex_site", "")

        self.client = CortexClient(
            self.get_parameter("cortex_host").value,
            self.get_parameter("cortex_port").value,
            self.get_parameter("cortex_timeout_s").value,
        )
        self._prev_text: str | None = None
        self._call_model_on_stop = bool(self.get_parameter("call_model_on_stop").value)
        self._site: Site | None = None
        site_path = str(self.get_parameter("site_path").value)
        if site_path:
            try:
                self._site = Site.load(site_path)
                self.get_logger().info(
                    f"site entity linker: {len(self._site.waypoints)} places from {site_path}"
                )
            except SiteError as exc:
                self.get_logger().warning(f"site not loaded, no entity linking: {exc}")
        self._service_process: subprocess.Popen | None = None
        if bool(self.get_parameter("autostart_service").value):
            self._ensure_service()

        group = ReentrantCallbackGroup()
        self.contract_pub = self.create_publisher(
            String, self.get_parameter("contract_topic").value, 10
        )
        self.stop_pub = self.create_publisher(Empty, self.get_parameter("stop_topic").value, 10)
        self.status_pub = self.create_publisher(
            String, self.get_parameter("status_topic").value, 10
        )
        self.create_subscription(
            String,
            self.get_parameter("text_topic").value,
            self._on_text,
            10,
            callback_group=group,
        )
        self.get_logger().info(
            f"CORTEX bridge ready: {self.client.host}:{self.client.port} -> "
            f"{self.get_parameter('contract_topic').value}"
        )

    def destroy_node(self) -> bool:
        process = self._service_process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                process.kill()
        return super().destroy_node()

    def _ensure_service(self) -> None:
        """Start the isolated CORTEX service when it is not already running."""
        if self.client.ping():
            self.get_logger().info("CORTEX service already running")
            return
        python = str(self.get_parameter("cortex_python").value)
        script = str(self.get_parameter("cortex_service_script").value)
        if not python or not script or not Path(python).exists() or not Path(script).exists():
            self.get_logger().warning(
                "CORTEX service not reachable and autostart paths are missing "
                f"(python={python!r}, script={script!r})"
            )
            return
        command = [
            python,
            script,
            "--host",
            str(self.get_parameter("cortex_host").value),
            "--port",
            str(self.get_parameter("cortex_port").value),
        ]
        run_dir = str(self.get_parameter("cortex_run_dir").value)
        site = str(self.get_parameter("cortex_site").value)
        if run_dir:
            command += ["--run-dir", run_dir]
        if site:
            command += ["--site", site]
        log_path = Path("/tmp/opencode/arv/cortex_service.log")
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_handle = log_path.open("a", encoding="utf-8")
        self._service_process = subprocess.Popen(
            command, stdout=log_handle, stderr=subprocess.STDOUT, start_new_session=True
        )
        self.get_logger().info(f"starting CORTEX service: {' '.join(command)}")
        deadline = time.monotonic() + 60.0
        while time.monotonic() < deadline:
            if self.client.ping():
                self.get_logger().info("CORTEX service ready")
                return
            time.sleep(0.5)
        self.get_logger().error(f"CORTEX service did not answer; see {log_path}")

    def _command(self, skill: str, **fields) -> dict:
        command = {
            "skill": skill,
            "place": None,
            "places": [],
            "distance_m": None,
            "angle_deg": None,
            "direction": None,
            "standoff_m": None,
            "magnitude": None,
            "condition": "none",
            "target": None,
            "heading": None,
            "repetitions": None,
            "mods": [],
            "conf": 1.0,
        }
        command.update(fields)
        return command

    def _contract(self, commands: list[dict], reason: str) -> dict:
        return {
            "contract_version": "1.1.0",
            "status": "accepted",
            "noul": 1.0,
            "n_cmds": len(commands),
            "relation": "sequence" if len(commands) > 1 else None,
            "commands": commands,
            "reason": reason,
            "_deterministic": reason,
        }

    def _places_in_text(self, text: str) -> list[str]:
        if self._site is None:
            return []
        normalized = f" {normalize_name(text)} "
        found: dict[str, tuple[int, int]] = {}
        for waypoint in self._site.waypoints.values():
            if waypoint.name == "home":
                continue
            for key in (waypoint.name, *waypoint.aliases):
                candidate = normalize_name(key)
                if not candidate:
                    continue
                index = normalized.find(f" {candidate} ")
                if index < 0:
                    continue
                after = normalized[index + len(candidate) + 1 :].lstrip()
                if after[:1].isdigit() and not candidate[-1:].isdigit():
                    continue
                best = found.get(waypoint.name)
                if best is None or len(candidate) > best[0]:
                    found[waypoint.name] = (len(candidate), index)
        ordered = sorted(found.items(), key=lambda item: item[1][1])
        return [name for name, _ in ordered]

    def _fast_contract(self, text: str) -> dict | None:
        """Deterministic fast path for structurally unambiguous orders.

        These are not language understanding: they are ARV's own command layer
        for orders the frozen model misses or maps to an unsafe skill. CORTEX
        still handles everything else.
        """
        turns = language.parse_spin(text)
        if turns is not None:
            return self._contract(
                [self._command("SPIN", turns=float(turns))],
                f"deterministic SPIN {turns}",
            )

        if language.wants_move_until(text):
            return self._contract(
                [self._command("MOVE_UNTIL", target="obstacle")],
                "deterministic MOVE_UNTIL obstacle",
            )

        normalized = normalize_name(text)
        if "patrull" in normalized:
            return None
        if any(word in normalized for word in ("despues", "luego", "y volve", "y regresa")):
            return None
        movement = any(
            word in normalized
            for word in ("anda", "ve a", "ir a", "recorre", "visita", "pasa por", "lleva")
        )
        if not movement:
            return None

        places = self._places_in_text(text)
        if len(places) >= 2:
            repetitions = language.parse_repetitions(text) or 1
            return self._contract(
                [self._command("PATROL", places=places, repetitions=repetitions)],
                f"deterministic PATROL {places} x{repetitions}",
            )
        if "tres lugares" in normalized or "3 lugares" in normalized:
            if self._site is None:
                return None
            picks = [
                waypoint.name
                for waypoint in self._site.waypoints.values()
                if waypoint.name != "home"
                and (waypoint.x**2 + waypoint.y**2) ** 0.5 > 0.6
            ][:3]
            if len(picks) >= 2:
                return self._contract(
                    [self._command("PATROL", places=picks, repetitions=1)],
                    f"deterministic PATROL three places {picks}",
                )
        return None

    @staticmethod
    def _place_stem(name: str) -> str:
        key = normalize_name(name)
        if "_" in key:
            key = key.rsplit("_", 1)[0]
        parts = key.rsplit(" ", 1)
        if len(parts) == 2 and parts[1].isdigit():
            key = parts[0]
        return key

    def _refine_places(self, contract: dict, text: str) -> None:
        """Deterministic site entity linking for a single instance name.

        CORTEX predicts a closed set of room types; the site knows concrete
        instances. The refinement runs only when the raw text names exactly one
        place: with two places the CORTEX decoder already resolved one per
        clause, and a single "best match" overwriting every command would send
        both commands to the same room. It never invents a place when the text
        is ambiguous.
        """
        if self._site is None or not isinstance(contract.get("commands"), list):
            return
        places = self._places_in_text(text)
        if len(places) != 1:
            return
        target = places[0]
        if target not in self._site.waypoints:
            return
        for command in contract["commands"]:
            place = command.get("place")
            if not place:
                continue
            resolved = self._site.resolve(place)
            if resolved is None:
                continue
            current = resolved.name
            if self._place_stem(current) != self._place_stem(target):
                continue
            if target == current:
                continue
            # An explicit instance ("habitación 2") always wins over the
            # generic type; a longer unnumbered alias also wins.
            normalized_target = normalize_name(target)
            if any(char.isdigit() for char in normalized_target) or len(
                normalized_target
            ) > len(normalize_name(str(place))):
                command["place"] = target
                self.get_logger().info(
                    f"site linker: place {place!r} -> {target!r} from text {text!r}"
                )

    def _publish_status(self, **fields) -> None:
        fields.setdefault("stamp", time.time())
        self.status_pub.publish(String(data=json.dumps(fields, ensure_ascii=False)))

    def _on_text(self, msg: String) -> None:
        text = (msg.data or "").strip()
        if not text:
            return
        started = time.perf_counter()
        unsupported = language.unsupported_action(text)
        if unsupported is not None:
            reason = (
                f"unsupported action {unsupported!r}: ARV cannot open, close, grasp, "
                "climb, speak or manipulate objects"
            )
            payload = {
                "contract_version": "1.1.0",
                "status": "rejected",
                "noul": 1.0,
                "n_cmds": 0,
                "relation": None,
                "commands": [],
                "reason": reason,
                "_source_text": text,
                "_latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
            }
            self.contract_pub.publish(String(data=json.dumps(payload, ensure_ascii=False)))
            self._publish_status(
                event="unsupported", text=text, error=reason, latency_ms=payload["_latency_ms"]
            )
            self.get_logger().warning(f"rejected unsupported action: {text!r} ({unsupported})")
            return
        if language.is_stop_command(text):
            self.stop_pub.publish(Empty())
            payload = dict(STOP_CONTRACT)
            payload["_source_text"] = text
            payload["_latency_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
            self.contract_pub.publish(String(data=json.dumps(payload, ensure_ascii=False)))
            self._publish_status(
                event="stop_keyword",
                text=text,
                latency_ms=payload["_latency_ms"],
            )
            self.get_logger().warning(f"STOP keyword preempted: {text!r}")
            if not self._call_model_on_stop:
                return

        missing_place = (
            self._site.missing_numbered_instance(text) if self._site is not None else None
        )
        if missing_place is not None:
            known = ", ".join(self._site.known_places()) if self._site is not None else ""
            reason = f"unknown place {missing_place!r}; known places: {known}"
            payload = {
                "contract_version": "1.1.0",
                "status": "rejected",
                "noul": 1.0,
                "n_cmds": 0,
                "relation": None,
                "commands": [],
                "reason": reason,
                "_source_text": text,
                "_latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
            }
            self.contract_pub.publish(String(data=json.dumps(payload, ensure_ascii=False)))
            self._publish_status(
                event="unknown_place", text=text, error=reason, latency_ms=payload["_latency_ms"]
            )
            self.get_logger().warning(f"rejected unknown numbered place: {text!r} ({missing_place})")
            return

        fast = self._fast_contract(text)
        if fast is not None:
            fast["_source_text"] = text
            fast["_latency_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
            self._prev_text = text
            self.contract_pub.publish(String(data=json.dumps(fast, ensure_ascii=False)))
            self._publish_status(
                event="deterministic",
                text=text,
                reason=fast.get("_deterministic"),
                latency_ms=fast["_latency_ms"],
            )
            self.get_logger().info(
                f"deterministic fast path: {text!r} -> {fast['_deterministic']}"
            )
            return

        try:
            contract = self.client.parse(text, prev=self._prev_text)
        except CortexError as exc:
            self._publish_status(event="cortex_error", text=text, error=str(exc))
            self.get_logger().error(str(exc))
            return

        contract["_source_text"] = text
        contract["_latency_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        self._refine_places(contract, text)
        self._prev_text = text
        self.contract_pub.publish(String(data=json.dumps(contract, ensure_ascii=False)))
        self._publish_status(
            event="contract",
            text=text,
            status=contract.get("status"),
            n_cmds=contract.get("n_cmds"),
            latency_ms=contract["_latency_ms"],
        )
        self.get_logger().info(
            f"text={text!r} status={contract.get('status')} "
            f"n_cmds={contract.get('n_cmds')} latency={contract['_latency_ms']:.1f} ms"
        )


def main(args=None) -> None:
    rclpy.init(args=args)
    node = CortexBridge()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
