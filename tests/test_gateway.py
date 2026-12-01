"""Gateway behavior using fake HA state and WebSocket objects, not a live HA."""
import asyncio
import importlib
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import aiohttp


def load_gateway():
    root = Path(__file__).parents[1] / "custom_components/ada"
    package = ModuleType("ada_test_gateway")
    package.__path__ = [str(root)]
    ha = ModuleType("homeassistant")
    ha.__path__ = []
    const = ModuleType("homeassistant.const")
    const.EVENT_STATE_CHANGED = "state_changed"
    core = ModuleType("homeassistant.core")
    core.callback = lambda function: function
    with patch.dict(sys.modules, {"ada_test_gateway": package,
                                  "homeassistant": ha,
                                  "homeassistant.const": const,
                                  "homeassistant.core": core}):
        return importlib.import_module("ada_test_gateway.gateway")


Gateway = load_gateway().Gateway


class States(dict):
    def async_entity_ids(self):
        return list(self)


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.states = States({
            "light.room": SimpleNamespace(name="Room", state="off", attributes={"supported_color_modes": ["rgb"], "secret": "hidden"}),
            "climate.ac": SimpleNamespace(name="AC", state="cool", attributes={"supported_features": 1, "min_temp": 16, "max_temp": 30, "temperature": 22}),
            "cover.gate": SimpleNamespace(name="Gate", state="closed", attributes={"device_class": "gate", "supported_features": 1}),
            "sensor.private": SimpleNamespace(name="Private", state="secret", attributes={}),
            "lock.door": SimpleNamespace(name="Door", state="locked", attributes={}),
        })
        self.call = AsyncMock()
        self.hass = SimpleNamespace(states=self.states, services=SimpleNamespace(
            async_call=self.call, has_service=lambda *_: True))
        self.entry = SimpleNamespace(options={"entities": ["light.room", "climate.ac", "cover.gate"]})
        self.gateway = Gateway(self.hass, self.entry)

    def command(self, entity="climate.ac", action="set_temperature", params=None, request_id="1"):
        return {"type": "command", "id": request_id, "entity_id": entity,
                "action": action, "params": {"temperature": 22} if params is None else params}

    async def test_snapshot_and_privacy(self):
        snapshot = self.gateway.snapshot()
        entities = {e["entity_id"]: e for e in snapshot["entities"]}
        self.assertEqual(set(entities), {"light.room", "climate.ac"})
        self.assertIn("set_temperature", entities["climate.ac"]["actions"])
        self.assertEqual(entities["climate.ac"]["readings"]["temperature"], 22)
        self.assertNotIn("hidden", json.dumps(snapshot))
        self.entry.options["entities"] = ["light.room"]
        self.assertEqual([e["entity_id"] for e in self.gateway.snapshot()["entities"]], ["light.room"])
        self.entry.options["entities"] = []  # no limit: exactly what is switched on, and still never the gate
        self.assertEqual({e["entity_id"] for e in self.gateway.snapshot()["entities"]}, {"light.room", "climate.ac"})
        self.gateway.shared = set()
        self.assertEqual(self.gateway.snapshot()["entities"], [])
        self.assertFalse(any(e["shared"] for e in self.gateway.catalog()["entities"]))

    async def test_command_and_deduplication(self):
        command = self.command()
        result = await self.gateway.command(command)
        self.assertTrue(result["ok"])
        self.call.assert_awaited_once_with("climate", "set_temperature",
            {"entity_id": "climate.ac", "temperature": 22}, blocking=True)
        self.assertEqual(await self.gateway.command(command), result)
        self.call.assert_awaited_once()
        self.assertEqual((await self.gateway.command(self.command(params={"temperature": 24})))["error"], "duplicate_id")

    async def test_forbidden_and_revoked(self):
        for command in (self.command("cover.gate", "open_cover", {}),
                        self.command("sensor.private", "turn_on", {}),
                        self.command(params={"temperature": 99}),
                        self.command(params={"temperature": 22, "entity_id": "all"})):
            self.assertFalse((await self.gateway.command(command))["ok"])
        self.entry.options["entities"] = ["light.room"]
        self.assertFalse((await self.gateway.command(self.command()))["ok"])
        self.entry.options["entities"] = []
        self.gateway.shared = set()
        self.assertFalse((await self.gateway.command(self.command()))["ok"])
        self.call.assert_not_awaited()

    async def test_unavailable(self):
        self.states["climate.ac"].state = "unavailable"
        self.assertEqual((await self.gateway.command(self.command()))["error"], "unavailable")
        self.assertEqual(next(e for e in self.gateway.snapshot()["entities"]
                              if e["entity_id"] == "climate.ac")["actions"], [])
        self.call.assert_not_awaited()

    async def test_service_failure(self):
        self.call.side_effect = RuntimeError("internal error")
        result = await self.gateway.command(self.command())
        self.assertFalse(result["ok"])
        self.assertNotIn("internal error", str(result))

    async def test_receive_and_publish(self):
        class Socket:
            def __init__(self, frames):
                self.frames = iter(frames)
                self.send_json = AsyncMock()
            def __aiter__(self):
                return self
            async def __anext__(self):
                try:
                    return next(self.frames)
                except StopIteration:
                    raise StopAsyncIteration
        frames = [SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data="invalid"),
                  SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(self.command()))]
        socket = Socket(frames)
        await self.gateway.receive(socket)
        socket.send_json.assert_awaited_once_with({"type": "result", "id": "1", "ok": True})
        socket.send_json.reset_mock()
        task = asyncio.create_task(self.gateway.publish(socket))
        try:
            await asyncio.sleep(0)
            self.assertEqual([c.args[0] for c in socket.send_json.await_args_list],
                             [self.gateway.catalog(), self.gateway.snapshot()])
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task


class ChooseInAdaTests(unittest.IsolatedAsyncioTestCase):
    """The Ada app switches devices on and off; Home Assistant keeps the upper bound and the safety rules."""

    def setUp(self):
        self.states = States({
            "light.room": SimpleNamespace(name="Room", state="off", attributes={"brightness": 3, "secret": "hidden"}),
            "switch.heater": SimpleNamespace(name="Heater", state="off", attributes={}),
            "sensor.temp": SimpleNamespace(name="Temp", state="21", attributes={"unit_of_measurement": "°C"}),
            "cover.gate": SimpleNamespace(name="Gate", state="closed", attributes={"device_class": "gate"}),
            "cover.blind": SimpleNamespace(name="Blind", state="open", attributes={"device_class": "blind"}),
            "light.group": SimpleNamespace(name="All", state="on", attributes={"entity_id": ["light.room"]}),
            "lock.door": SimpleNamespace(name="Door", state="locked", attributes={}),
            "alarm_control_panel.home": SimpleNamespace(name="Alarm", state="armed", attributes={}),
            "camera.yard": SimpleNamespace(name="Yard", state="idle", attributes={}),
        })
        self.call = AsyncMock()
        self.hass = SimpleNamespace(states=self.states, services=SimpleNamespace(async_call=self.call, has_service=lambda *_: True))
        self.entry = SimpleNamespace(options={})
        self.saved = []

        async def save(entities):
            self.saved.append(entities)
        self.gateway = Gateway(self.hass, self.entry, None, save)

    def share(self, entity, shared=True, request_id="s1"):
        return self.gateway.share({"type": "share", "id": request_id, "entity_id": entity, "shared": shared})

    def test_catalog_offers_only_safe_devices_by_name(self):
        catalog = self.gateway.catalog()
        self.assertEqual(catalog["type"], "catalog")
        self.assertEqual([e["entity_id"] for e in catalog["entities"]], ["cover.blind", "light.room", "switch.heater", "sensor.temp"])
        self.assertEqual(set(catalog["entities"][0]), {"entity_id", "name", "shared"})
        self.assertNotIn("hidden", json.dumps(catalog))
        self.assertNotIn("21", json.dumps(catalog))  # no state of a device that is not shared
        self.assertFalse(any(e["shared"] for e in catalog["entities"]))

    def test_nothing_is_shared_until_switched_on(self):
        self.assertEqual(self.gateway.snapshot()["entities"], [])

    async def test_switch_on_and_off(self):
        self.assertTrue((await self.share("light.room"))["ok"])
        self.assertEqual([e["entity_id"] for e in self.gateway.snapshot()["entities"]], ["light.room"])
        self.assertTrue(self.gateway.dirty.is_set())
        self.assertTrue(next(e for e in self.gateway.catalog()["entities"] if e["entity_id"] == "light.room")["shared"])
        self.assertEqual(self.saved, [["light.room"]])
        command = {"type": "command", "id": "c1", "entity_id": "light.room", "action": "turn_on", "params": {}}
        self.assertTrue((await self.gateway.command(command))["ok"])
        self.assertTrue((await self.share("light.room", False, "s2"))["ok"])
        self.assertEqual(self.gateway.snapshot()["entities"], [])
        self.assertEqual(self.saved[-1], [])
        self.assertFalse((await self.gateway.command({**command, "id": "c2"}))["ok"])

    async def test_unsafe_or_outside_the_limit_is_refused(self):
        for entity in ("cover.gate", "light.group", "lock.door", "alarm_control_panel.home", "camera.yard", "light.missing", "LIGHT.room", None):
            self.assertEqual((await self.share(entity))["error"], "unknown_device", entity)
        self.entry.options["entities"] = ["light.room"]
        self.assertEqual((await self.share("switch.heater"))["error"], "unknown_device")
        self.assertEqual([e["entity_id"] for e in self.gateway.catalog()["entities"]], ["light.room"])
        self.assertEqual(self.saved, [])
        self.assertEqual(self.gateway.snapshot()["entities"], [])

    async def test_limit_narrowed_later_wins_over_an_old_choice(self):
        self.assertTrue((await self.share("switch.heater"))["ok"])
        self.entry.options["entities"] = ["light.room"]
        self.assertEqual(self.gateway.allowed, set())
        self.assertFalse((await self.gateway.command({"type": "command", "id": "c1", "entity_id": "switch.heater", "action": "turn_on", "params": {}}))["ok"])
        self.call.assert_not_awaited()

    async def test_malformed_share(self):
        for msg in ({"type": "share", "entity_id": "light.room", "shared": True},
                    {"type": "share", "id": "x", "entity_id": "light.room", "shared": "yes"}):
            self.assertEqual((await self.gateway.share(msg))["error"], "invalid_command")
        self.assertEqual(self.saved, [])

    async def test_failed_save_changes_nothing(self):
        async def broken(_):
            raise OSError("disk")
        self.gateway.save = broken
        self.assertEqual((await self.share("light.room"))["error"], "save_failed")
        self.assertEqual(self.gateway.shared, set())

    def test_old_install_keeps_its_list(self):
        entry = SimpleNamespace(options={"entities": ["light.room"]})
        gateway = Gateway(self.hass, entry)
        self.assertEqual([e["entity_id"] for e in gateway.snapshot()["entities"]], ["light.room"])
        self.assertEqual(Gateway(self.hass, entry, ["light.room", "switch.heater"]).allowed, {"light.room"})

    async def test_too_many(self):
        for i in range(200):
            self.states[f"light.l{i}"] = SimpleNamespace(name=f"L{i}", state="off", attributes={})
        self.gateway.shared = {f"light.l{i}" for i in range(200)}
        self.assertEqual((await self.share("light.room"))["error"], "too_many")
        self.assertTrue((await self.share("light.l0", False))["ok"])

    def test_a_huge_house_keeps_what_can_be_controlled(self):
        for i in range(600):
            self.states[f"sensor.s{i:03}"] = SimpleNamespace(name="S", state="1", attributes={})
        ids = [e["entity_id"] for e in self.gateway.catalog()["entities"]]
        self.assertEqual(len(ids), 500)
        self.assertEqual(ids[:3], ["cover.blind", "light.room", "switch.heater"])

    async def test_catalog_is_sent_only_when_it_changes(self):
        socket = SimpleNamespace(send_json=AsyncMock())
        task = asyncio.create_task(self.gateway.publish(socket))
        try:
            await asyncio.sleep(0)
            self.gateway.dirty.set()
            await asyncio.sleep(0.6)
            kinds = [c.args[0]["type"] for c in socket.send_json.await_args_list]
            self.assertEqual(kinds, ["catalog", "snapshot", "snapshot"])
            await self.share("light.room")
            await asyncio.sleep(0.6)
            kinds = [c.args[0]["type"] for c in socket.send_json.await_args_list]
            self.assertEqual(kinds[3:], ["catalog", "snapshot"])
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task


    async def test_the_list_and_snapshot_go_before_the_answer(self):
        socket = SimpleNamespace(send_json=AsyncMock())

        class Frames:
            def __init__(self, frames):
                self.frames = iter(frames)
            def __aiter__(self):
                return self
            async def __anext__(self):
                try:
                    return next(self.frames)
                except StopIteration:
                    raise StopAsyncIteration
        frames = Frames([SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(
            {"type": "share", "id": "s1", "entity_id": "light.room", "shared": True}))])
        frames.send_json = socket.send_json
        await self.gateway.receive(frames)
        sent = [c.args[0] for c in socket.send_json.await_args_list]
        self.assertEqual([m["type"] for m in sent], ["catalog", "snapshot", "result"])
        self.assertEqual([e["entity_id"] for e in sent[1]["entities"]], ["light.room"])
        self.assertEqual(sent[2], {"type": "result", "id": "s1", "ok": True})
