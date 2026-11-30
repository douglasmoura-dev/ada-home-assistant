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


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.states = {
            "light.room": SimpleNamespace(name="Room", state="off", attributes={"supported_color_modes": ["rgb"], "secret": "hidden"}),
            "climate.ac": SimpleNamespace(name="AC", state="cool", attributes={"supported_features": 1, "min_temp": 16, "max_temp": 30, "temperature": 22}),
            "cover.gate": SimpleNamespace(name="Gate", state="closed", attributes={"device_class": "gate", "supported_features": 1}),
            "sensor.private": SimpleNamespace(name="Private", state="secret", attributes={}),
        }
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
        self.entry.options["entities"] = []
        self.assertEqual(self.gateway.snapshot()["entities"], [])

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
        self.entry.options["entities"] = []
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
            socket.send_json.assert_awaited_once_with(self.gateway.snapshot())
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
