"""Pure protocol regression tests."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("ada_protocol", Path(__file__).parents[1] / "custom_components/ada/protocol.py")
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)


class ProtocolTests(unittest.TestCase):
    def command(self, entity, action, params=None, attrs=None, allowed=None, **extra):
        msg = {"type": "command", "id": "1", "entity_id": entity, "action": action}
        if params is not None:
            msg["params"] = params
        msg.update(extra)
        return p.validate_command(msg, {entity} if allowed is None else allowed, attrs or {})

    def test_real_feature_flags(self):
        """Home Assistant reports supported_features as an IntFlag subclass; v0.2.0 compared type() with int and announced nothing."""
        from enum import IntFlag

        class ClimateEntityFeature(IntFlag):
            TARGET_TEMPERATURE = 1
            TURN_OFF = 128
            TURN_ON = 256

        attrs = {"supported_features": ClimateEntityFeature(1 | 128 | 256), "min_temp": 16, "max_temp": 30}
        self.assertEqual(sorted(p.capabilities("climate", attrs)), ["set_temperature", "turn_off", "turn_on"])
        self.assertEqual(p.capabilities("fan", {"supported_features": True}), {})

    def test_origin(self):
        self.assertEqual(p.server_origin("https://ada.example/"), "https://ada.example")
        for v in ("http://ada.example", "https://x/a", "https://user@x", "https://x:8123", "https://x?q=1"):
            with self.assertRaises(ValueError):
                p.server_origin(v)

    def test_climate(self):
        attrs = {"supported_features": 1 | 8 | 32 | 128 | 256, "min_temp": 16,
                 "max_temp": 30, "hvac_modes": ["cool", "off"], "fan_modes": ["low", "high"],
                 "swing_modes": ["on", "off"]}
        self.assertEqual(self.command("climate.ac", "set_temperature", {"temperature": 22}, attrs),
                         ("climate", "set_temperature", {"entity_id": "climate.ac", "temperature": 22}))
        self.command("climate.ac", "set_hvac_mode", {"hvac_mode": "cool"}, attrs)
        self.command("climate.ac", "set_fan_mode", {"fan_mode": "high"}, attrs)
        self.command("climate.ac", "set_swing_mode", {"swing_mode": "on"}, attrs)
        for v in (15, 31, True, float("nan"), float("inf"), 10**1000, "22"):
            with self.assertRaises(ValueError):
                self.command("climate.ac", "set_temperature", {"temperature": v}, attrs)
        with self.assertRaises(ValueError):
            self.command("climate.ac", "set_hvac_mode", {"hvac_mode": "heat"}, attrs)
        with self.assertRaises(ValueError):
            self.command("climate.ac", "set_temperature", {"temperature": 22}, {})

    def test_light(self):
        attrs = {"supported_color_modes": ["rgb"]}
        self.assertEqual(self.command("light.room", "set_color", {"rgb_color": [255, 0, 1]}, attrs)[1], "turn_on")
        self.command("light.room", "set_brightness", {"brightness_pct": 80}, attrs)
        for v in ([256, 0, 0], [True, 0, 0], [0, 0], "red"):
            with self.assertRaises(ValueError):
                self.command("light.room", "set_color", {"rgb_color": v}, attrs)

    def test_fan_media_vacuum_humidifier(self):
        self.command("fan.room", "set_percentage", {"percentage": 50}, {"supported_features": 1})
        self.command("fan.room", "oscillate", {"oscillating": True}, {"supported_features": 2})
        self.command("media_player.tv", "volume_set", {"volume_level": .5}, {"supported_features": 4})
        self.command("media_player.tv", "select_source", {"source": "HDMI 1"}, {"supported_features": 2048, "source_list": ["HDMI 1"]})
        self.command("vacuum.robot", "return_to_base", attrs={"supported_features": 16})
        self.command("humidifier.room", "set_humidity", {"humidity": 45}, {"min_humidity": 30, "max_humidity": 60})

    def test_cover_safety(self):
        self.command("cover.curtain", "set_cover_position", {"position": 50}, {"device_class": "curtain", "supported_features": 4})
        for cls in ("gate", "garage", "door", "window", None):
            with self.assertRaises(ValueError):
                self.command("cover.gate", "open_cover", attrs={"device_class": cls, "supported_features": 1})
        self.assertEqual(p.capabilities("cover", {"supported_features": 15}), {})

    def test_blocked_domains_groups_and_targets(self):
        for entity in ("lock.front_door", "camera.room", "alarm_control_panel.home", "script.test", "light.*"):
            with self.assertRaises(ValueError):
                self.command(entity, "turn_on")
        with self.assertRaises(ValueError):
            self.command("light.room", "turn_on", allowed=set())
        with self.assertRaises(ValueError):
            self.command("light.group", "turn_on", attrs={"entity_id": ["light.room"]})
        with self.assertRaises(ValueError):
            self.command("switch.room", "turn_on", {"entity_id": "all"})
        with self.assertRaises(ValueError):
            self.command("light.room", "turn_on", service_data={"entity_id": "all"})
        with self.assertRaises(ValueError):
            self.command("sensor.temp", "turn_on")

    def test_bad_parameters_and_selection(self):
        for v in (True, -1, 101, 50.5):
            with self.assertRaises(ValueError):
                self.command("fan.room", "set_percentage", {"percentage": v}, {"supported_features": 1})
        self.assertEqual(p.validate_entities(["climate.ac", "climate.ac"]), ["climate.ac"])
        for values in (["camera.a"], ["light.*"], ["light.a"] * 201, "light.a"):
            with self.assertRaises(ValueError):
                p.validate_entities(values)

    def test_readings_privacy(self):
        self.assertEqual(p.readings("climate", {"current_temperature": 25, "secret": "token"}), {"current_temperature": 25})
        self.assertEqual(p.readings("media_player", {"media_title": "private", "volume_level": .4}), {"volume_level": .4})
