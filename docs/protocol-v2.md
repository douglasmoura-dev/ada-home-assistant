# Ada Home Gateway protocol v2 (draft)

Version 2 extends [v1](protocol-v1.md). It is not backward compatible at handshake. The same pairing endpoint and WSS path are used; both the pair request and hello/ready messages use protocol: 2. The v1 security, authentication, tenant binding, expiry, revocation, timeouts, deduplication and no-replay requirements remain mandatory. No server implementation is included here.

## Capability discovery

Each snapshot entity includes actions (sorted array of strings), capabilities (object mapping action names to parameter schemas), and readings (allowlisted display attributes). Snapshots are authoritative; never infer capabilities from domain alone. Unavailable entities have no actions.

Example:

    {"type":"snapshot","entities":[{"entity_id":"climate.bedroom","name":"AC","state":"cool","actions":["set_temperature"],"capabilities":{"set_temperature":{"temperature":{"type":"number","minimum":16,"maximum":30}}},"readings":{"current_temperature":25,"temperature":22}}]}

Schemas: empty object = no params. Each action may declare one required key with type integer, number (inclusive min/max), string (enum), boolean, or rgb (three integers 0–255). Numeric values reject booleans and non-finite values. Temperature uses the HA entity's native displayed unit and bounds; server must respect HA configuration and not assume Celsius. No arbitrary attributes or raw service payloads.

## Device list and choosing in Ada (0.3.0)

The integration sends the devices it may offer, names only, whenever the list changes (and on every connection):

    {"type":"catalog","entities":[{"entity_id":"light.kitchen","name":"Kitchen","shared":false}]}

Offered means: an allowed domain, safe attributes (no groups, only curtain/blind/shade covers) and inside the optional limit set in Home Assistant (empty = no limit). At most 500, controllable devices before read-only sensors. Ada switches a device on or off with:

    {"type":"share","id":"unique-request-id","entity_id":"light.kitchen","shared":true}

The integration decides again (`unknown_device` when not offered, `too_many` above 200 shared, `save_failed` when the choice cannot be stored), stores the choice, sends the new `catalog` and `snapshot`, then the `result`. The snapshot is what is shared; commands are accepted only for shared devices still inside the limit.

## Command

    {"type":"command","id":"unique-request-id","entity_id":"climate.bedroom","action":"set_temperature","params":{"temperature":22}}

No-argument actions may omit params or send {}. Extra keys and targets are forbidden. The server must validate capabilities and user authorization before dispatch; HA independently revalidates current attributes and local allowlist before executing. Result format unchanged. Duplicate fingerprint includes action and validated parameter data.

## Supported controls

| Domain | Actions, when advertised by HA |
|---|---|
| light | turn_on/off, set_brightness (brightness_pct), set_color (rgb_color) |
| switch | turn_on/off |
| fan | turn_on/off, set_percentage, oscillate |
| climate | turn_on/off, set_hvac_mode, set_temperature, set_fan_mode, set_swing_mode |
| media_player | turn_on/off, media_play/pause/stop, volume_set, volume_mute, select_source |
| cover | open_cover, close_cover, stop_cover, set_cover_position |
| vacuum | start, pause, stop, return_to_base, set_fan_speed |
| humidifier | turn_on/off, set_humidity, set_mode |
| sensor, binary_sensor | Read-only |

Only curtain, blind and shade cover device classes are eligible; gates, garage doors, doors, unknown covers and obvious grouped entities are rejected. HA admin must also never authorize disguised proxy switches, template entities or dangerous devices. Server must enforce voice confirmation and safety policy independently. No maps, camera images, media content URLs, generic scripts or service calls are exposed.

## Deployment

Server and connector must agree on protocol 2 before pairing. This preview requires tests against a real HA installation and Ada server. The connector does not implement the central backend.
