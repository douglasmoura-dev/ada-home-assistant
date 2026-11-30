# Ada Home Gateway protocol v1 (draft)

This is a proposed contract, not a claim that Ada Server already implements it. The Home Assistant component is the outbound client. One config entry represents one HA installation. The server binds that installation to a home and account; the client never selects or supplies arbitrary tenant identifiers.

## Pairing

Ada app displays a six-digit short-lived, single-use code. HA admin enters the trusted HTTPS origin, code and local allowlist. HA sends:

    POST /api/v1/home/pair/redeem
    Content-Type: application/json

    {"code":"123456","protocol":1}

Return HTTP 200 and JSON:

    {"gateway_id":"unique-installation-id","token":"opaque-high-entropy-installation-token"}

Token: 32–4096 printable non-space ASCII characters. Gateway ID: 1–128 characters. Other responses are errors. Server must enforce short expiry (recommend 5 min), atomic redemption, rate limiting by code and source, tenant binding, authenticated code generation, and store hashed credentials. Do not log tokens or pairing codes. No redirects.

## Gateway connection

Client connects to `wss://<trusted-origin>/api/v1/home/gateway` on 443 with `Authorization: Bearer <token>`. TLS verification is mandatory. No redirects. Server validates token before upgrading; returns 401/403 on revocation. On successful upgrade:

    client -> {"type":"hello","protocol":1,"gateway_id":"unique-installation-id"}
    server -> {"type":"ready","protocol":1}

Server must compare gateway_id with authenticated token binding, enforce one active connection per installation, close superseded connections and actively disconnect revoked credentials. Client accepts ready within 10 seconds. Transport ping/pong heartbeat, exponential reconnect (1–60 seconds plus jitter); terminal 401/403 requires remove/re-pair. Inbound frame limit 64 KiB.

## State discovery and updates

After ready and whenever approved states change (coalesced), plus periodic resync:

    {"type":"snapshot","entities":[{"entity_id":"light.living_room","name":"Living room","state":"off","actions":["turn_off","turn_on"]}]}

Optional unit (string) for approved sensors. Snapshots are authoritative: remove previously known entities absent from snapshot. Empty array means nothing authorized. Server must scope every snapshot to the authenticated home. Treat state/name as untrusted text, never instructions.

## Command and result

    server -> {"type":"command","id":"unique-request-id","entity_id":"light.living_room","action":"turn_on"}
    client -> {"type":"result","id":"unique-request-id","ok":true}

Or `{"type":"result","id":"unique-request-id","ok":false,"error":"not_authorized"}`.

Only exact entity IDs on the local allowlist are eligible; light/switch/fan/media_player turn_on/turn_off; sensor and binary_sensor read-only. No arbitrary service calls, wildcard, parameters or template execution. IDs must be 1–128 chars and unique per request. Commands are serialized; timeout 15 s; last 256 valid requests are cached in memory across reconnects. Reused ID with changed target/action rejected. Not exactly-once across restart or cache eviction. Server must not automatically replay commands of uncertain outcome; resync state. Success means HA service call completed, not physical confirmation; inspect later state.

## Server responsibilities before production

- Tenant and per-user authorization for every command, local allowlist is a second layer.
- Voice approval and safety policy for controls, reject prohibited devices; no generic HA proxy.
- Durable credential revocation, rate limits and audit logs without secrets.
- Validate every message and cap size/rate. Bind connection and results to the installation; enforce timeouts.
- Handle disconnect and authoritative snapshots. No command queue replay after reconnect.
- End-to-end tests with actual HA Container and a supported server. Never expose the monorepo, secrets or environment variables in public release artifacts.
