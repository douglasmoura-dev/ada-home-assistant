"""Bounded, outbound-only gateway with local command authorization."""
import asyncio
from collections import OrderedDict
import contextlib
import json
import logging
import random

import aiohttp
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import callback

from .const import CONF_ENTITIES, CONF_GATEWAY_ID, CONF_SERVER, CONF_TOKEN, PROTOCOL_VERSION
from .protocol import (ENTITY_ID, DOMAINS, MAX_ENTITIES, capabilities, entity_allowed, readings, safe_attributes,
                       server_origin, validate_command)

_LOGGER = logging.getLogger(__name__)
MAX_FRAME = 65536
MAX_COMMANDS = 256
MAX_CATALOG = 500


class Gateway:
    def __init__(self, hass, entry, shared=None, save=None):
        self.hass = hass
        self.entry = entry
        # What the person switched on in the Ada app; before the first choice, the list picked in Home Assistant.
        self.shared = set(entry.options.get(CONF_ENTITIES, []) if shared is None else shared)
        self.save = save
        self.sent_catalog = None
        self.task = None
        self.unsubscribe = None
        self.dirty = asyncio.Event()
        self.recent = OrderedDict()

    @property
    def limit(self):
        """The upper bound set in Home Assistant; empty offers every device that passes the local safety rules."""
        return set(self.entry.options.get(CONF_ENTITIES, []))

    def offered(self, entity_id):
        limit = self.limit
        if (not isinstance(entity_id, str) or ENTITY_ID.fullmatch(entity_id) is None
                or entity_id.partition(".")[0] not in DOMAINS or (limit and entity_id not in limit)):
            return False
        state = self.hass.states.get(entity_id)
        return state is not None and safe_attributes(entity_id.partition(".")[0], state.attributes)

    @property
    def allowed(self):
        return {entity_id for entity_id in self.shared if self.offered(entity_id)}

    def catalog(self):
        """Every device the person may switch on in the Ada app: names only, never states or attributes of what is not shared."""
        # In a very large house, things Ada can control come before read-only sensors when the list is cut.
        ids = sorted((e for e in self.hass.states.async_entity_ids() if self.offered(e)),
                     key=lambda e: (e.partition(".")[0] in ("sensor", "binary_sensor"), e))[:MAX_CATALOG]
        return {"type": "catalog", "entities": [
            {"entity_id": e, "name": str(self.hass.states.get(e).name)[:128], "shared": e in self.shared} for e in ids]}

    async def share(self, msg):
        """Switch one offered device on or off from the Ada app; the local rules decide again."""
        request_id = msg.get("id")
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128 or not isinstance(msg.get("shared"), bool):
            return {"type": "result", "id": request_id if isinstance(request_id, str) else None, "ok": False, "error": "invalid_command"}
        entity = msg.get("entity_id")
        if not self.offered(entity):
            return {"type": "result", "id": request_id, "ok": False, "error": "unknown_device"}
        if msg["shared"] and entity not in self.shared and len(self.allowed) >= MAX_ENTITIES:
            return {"type": "result", "id": request_id, "ok": False, "error": "too_many"}
        shared = (self.shared | {entity}) if msg["shared"] else (self.shared - {entity})
        try:
            if self.save:
                await self.save(sorted(shared))
        except Exception:  # the choice must survive a restart; if it cannot be stored, nothing changes
            _LOGGER.warning("Ada could not store the shared devices")
            return {"type": "result", "id": request_id, "ok": False, "error": "save_failed"}
        self.shared = shared
        self.dirty.set()
        return {"type": "result", "id": request_id, "ok": True}

    def start(self):
        @callback
        def changed(event):
            if entity_allowed(event.data.get("entity_id"), self.allowed):
                self.dirty.set()
        self.unsubscribe = self.hass.bus.async_listen(EVENT_STATE_CHANGED, changed)
        self.task = self.entry.async_create_background_task(
            self.hass, self.run(), "ada_gateway")

    async def stop(self):
        if self.unsubscribe:
            self.unsubscribe()
            self.unsubscribe = None
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
            self.task = None

    def snapshot(self):
        entities = []
        allowed = self.allowed
        for entity_id in sorted(allowed)[:MAX_ENTITIES]:
            if not entity_allowed(entity_id, allowed):
                continue
            state = self.hass.states.get(entity_id)
            if state is None:
                continue
            domain = entity_id.partition(".")[0]
            if not safe_attributes(domain, state.attributes):
                continue
            caps = capabilities(domain, state.attributes)
            if state.state in ("unknown", "unavailable"):
                caps = {}
            item = {"entity_id": entity_id, "name": str(state.name)[:128],
                    "state": str(state.state)[:255], "actions": sorted(caps),
                    "capabilities": caps, "readings": readings(domain, state.attributes)}
            unit = state.attributes.get("unit_of_measurement")
            if isinstance(unit, str):
                item["unit"] = unit[:32]
            entities.append(item)
        return {"type": "snapshot", "entities": entities}

    async def publish(self, ws):
        # Coalesce bursts and periodically send an authoritative full snapshot.
        self.sent_catalog = None
        while True:
            self.dirty.clear()
            catalog = self.catalog()
            if catalog != self.sent_catalog:
                await ws.send_json(catalog)
                self.sent_catalog = catalog
            await ws.send_json(self.snapshot())
            try:
                await asyncio.wait_for(self.dirty.wait(), timeout=60)
            except asyncio.TimeoutError:
                pass
            await asyncio.sleep(0.5)

    async def command(self, msg):
        request_id = msg.get("id")
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
            return {"type": "result", "id": None, "ok": False, "error": "invalid_command"}
        entity = msg.get("entity_id")
        if not entity_allowed(entity, self.allowed):
            return {"type": "result", "id": request_id, "ok": False, "error": "not_authorized"}
        state = self.hass.states.get(entity)
        if state is None or state.state in ("unknown", "unavailable"):
            return {"type": "result", "id": request_id, "ok": False, "error": "unavailable"}
        try:
            domain, action, data = validate_command(msg, self.allowed, state.attributes)
        except ValueError as exc:
            return {"type": "result", "id": request_id, "ok": False, "error": str(exc)}
        fingerprint = (domain, msg["action"], json.dumps(data, sort_keys=True))
        if request_id in self.recent:
            previous, result = self.recent[request_id]
            if previous != fingerprint:
                return {"type": "result", "id": request_id, "ok": False, "error": "duplicate_id"}
            return result
        result = {"type": "result", "id": request_id, "ok": False, "error": "execution_failed"}
        self.recent[request_id] = (fingerprint, result)
        while len(self.recent) > MAX_COMMANDS:
            self.recent.popitem(last=False)
        # Recheck local authorization and entity existence before every invocation.
        if entity_allowed(entity, self.allowed) and self.hass.services.has_service(domain, action):
            try:
                await asyncio.wait_for(self.hass.services.async_call(
                    domain, action, data, blocking=True), timeout=15)
                result = {"type": "result", "id": request_id, "ok": True}
            except Exception:
                _LOGGER.warning("Ada command did not complete")
        self.recent[request_id] = (fingerprint, result)
        return result

    async def receive(self, ws):
        async for frame in ws:
            if frame.type != aiohttp.WSMsgType.TEXT:
                if frame.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSE):
                    break
                continue
            try:
                msg = json.loads(frame.data)
            except (ValueError, RecursionError):
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "command":
                await ws.send_json(await self.command(msg))
            elif msg.get("type") == "share":
                result = await self.share(msg)
                if result["ok"]:  # the new list and snapshot go before the answer, so Ada shows them as soon as it reads the answer
                    self.sent_catalog = self.catalog()
                    await ws.send_json(self.sent_catalog)
                    await ws.send_json(self.snapshot())
                await ws.send_json(result)

    async def run(self):
        delay = 1
        url = server_origin(self.entry.data[CONF_SERVER]).replace("https://", "wss://", 1)
        url += "/api/v1/home/gateway"
        headers = {"Authorization": "Bearer " + self.entry.data[CONF_TOKEN]}
        while True:
            try:
                async def reject_redirect(session, context, params):
                    raise aiohttp.ClientConnectionError("Gateway redirects are forbidden")

                trace = aiohttp.TraceConfig()
                trace.on_request_redirect.append(reject_redirect)
                async with aiohttp.ClientSession(trace_configs=[trace]) as session:
                    async with asyncio.timeout(20):
                        ws = await session.ws_connect(
                            url, headers=headers, heartbeat=30, max_msg_size=MAX_FRAME,
                            timeout=aiohttp.ClientWSTimeout(ws_close=5))
                    async with ws:
                        await ws.send_json({"type": "hello", "protocol": PROTOCOL_VERSION,
                                            "gateway_id": self.entry.data[CONF_GATEWAY_ID]})
                        frame = await asyncio.wait_for(ws.receive(), 10)
                        if frame.type != aiohttp.WSMsgType.TEXT or json.loads(frame.data) != {
                            "type": "ready", "protocol": PROTOCOL_VERSION
                        }:
                            raise ValueError("unsupported protocol")
                        delay = 1
                        tasks = [asyncio.create_task(self.publish(ws)), asyncio.create_task(self.receive(ws))]
                        try:
                            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                            for task in done:
                                task.result()
                        finally:
                            for task in tasks:
                                task.cancel()
                            await asyncio.gather(*tasks, return_exceptions=True)
            except aiohttp.WSServerHandshakeError as exc:
                if exc.status in (401, 403):
                    _LOGGER.warning("Ada gateway authorization revoked; remove and pair again")
                    return
                _LOGGER.warning("Ada gateway handshake failed; retrying")
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, RecursionError, OSError):
                _LOGGER.debug("Ada gateway disconnected; retrying")
            await asyncio.sleep(delay + random.random())
            delay = min(delay * 2, 60)
