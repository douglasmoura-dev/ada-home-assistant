"""Dependency-free regression tests for the gateway's trust boundary."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "ada_protocol", Path(__file__).parents[1] / "custom_components/ada/protocol.py")
protocol = importlib.util.module_from_spec(spec)
spec.loader.exec_module(protocol)


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.allowed = {"light.living_room", "sensor.temperature", "lock.front_door"}

    def command(self, **kwargs):
        return {"type": "command", "id": "request-1",
                "entity_id": "light.living_room", "action": "turn_on"} | kwargs

    def test_origin(self):
        self.assertEqual(protocol.server_origin("https://ada.example/"), "https://ada.example")
        for invalid in ("http://ada.example", "https://a.example/path", "https://user@a.example",
                        "https://a.example?x=1", "https://a.example:8123", "https://a.example#x"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                protocol.server_origin(invalid)

    def test_approved_light(self):
        self.assertEqual(protocol.validate_command(self.command(), self.allowed),
                         ("light", "turn_on", "light.living_room"))

    def test_empty_allowlist(self):
        with self.assertRaises(ValueError):
            protocol.validate_command(self.command(), set())

    def test_reject_unapproved_and_sensitive(self):
        for entity in ("light.other", "lock.front_door", "camera.living_room", "light.*", None, []):
            with self.subTest(entity=entity), self.assertRaises(ValueError):
                protocol.validate_command(self.command(entity_id=entity), self.allowed)

    def test_reject_unsupported_action(self):
        for action in ("toggle", "unlock", "call_service", [], None):
            with self.subTest(action=action), self.assertRaises(ValueError):
                protocol.validate_command(self.command(action=action), self.allowed)

    def test_sensor_read_only(self):
        with self.assertRaises(ValueError):
            protocol.validate_command(self.command(entity_id="sensor.temperature"), self.allowed)

    def test_reject_extra_arguments(self):
        with self.assertRaises(ValueError):
            protocol.validate_command(self.command(service_data={"entity_id": "all"}), self.allowed)

    def test_reject_invalid_id(self):
        for request_id in ("", 123, "x" * 129):
            with self.assertRaises(ValueError):
                protocol.validate_command(self.command(id=request_id), self.allowed)

    def test_selection_bounds(self):
        self.assertEqual(protocol.validate_entities(["light.a", "light.a"]), ["light.a"])
        self.assertEqual(protocol.validate_entities([]), [])
        for values in (["camera.a"], ["lock.a"], ["light."], ["light.a"] * 201, "light.a"):
            with self.assertRaises(ValueError):
                protocol.validate_entities(values)


if __name__ == "__main__":
    unittest.main()
