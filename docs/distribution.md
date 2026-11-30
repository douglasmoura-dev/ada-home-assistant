# Distribution checklist

The public repository is the connector source and distribution repository. Do not upload the Ada server, private configuration, or credentials.

## One-time GitHub repository settings

In the public repository's About panel (gear icon), set:

- Description: Native Home Assistant integration for the Ada personal assistant.
- Topics: home-assistant, home-assistant-integration, hacs, smart-home.

These are real repository metadata, not manifest fields. HACS validation intentionally remains enabled; do not bypass its checks.

## Release gate

1. Confirm Python and HACS validation succeed.
2. Validate install/config flow, connection and revocation against an actual Home Assistant instance and the Ada server implementing protocol v2.
3. Confirm the local allowlist and server-side user authorization, safety policy and tenant isolation.
4. Create a GitHub Release with a tag matching manifest version (e.g. v0.2.0) only after these checks pass.
5. Test installation from the HACS custom repository URL. Submit to the default HACS catalog separately when ready.

The gateway unit tests use fake HA state/service and WebSocket objects. They do not certify a real TLS connection, Home Assistant lifecycle, or production server behavior.
