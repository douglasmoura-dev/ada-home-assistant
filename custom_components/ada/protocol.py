"""Pure validation helpers for the versioned gateway contract."""
from urllib.parse import urlsplit

DOMAINS = {"light", "switch", "fan", "media_player", "sensor", "binary_sensor"}
ACTIONS = {
    "light": {"turn_on", "turn_off"},
    "switch": {"turn_on", "turn_off"},
    "fan": {"turn_on", "turn_off"},
    "media_player": {"turn_on", "turn_off"},
}
MAX_ENTITIES = 200


def server_origin(value: str) -> str:
    """Accept only a TLS origin, not credentials, paths or arbitrary URLs."""
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError("invalid server")
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.password is not None or url.query or url.fragment
            or url.path not in ("", "/") or url.port not in (None, 443)):
        raise ValueError("invalid server")
    return f"https://{url.netloc}"


def entity_allowed(entity_id: str, allowed: set[str]) -> bool:
    """Allow only an exact locally approved entity in a supported domain."""
    return (isinstance(entity_id, str) and entity_id in allowed
            and entity_id.partition(".")[0] in DOMAINS)


def validate_entities(values: list[str]) -> list[str]:
    if not isinstance(values, list) or len(values) > MAX_ENTITIES:
        raise ValueError("invalid entities")
    if any(not isinstance(v, str) or v.count(".") != 1
           or not v.partition(".")[2] or v.partition(".")[0] not in DOMAINS
           for v in values):
        raise ValueError("invalid entities")
    return sorted(set(values))


def validate_command(msg: dict, allowed: set[str]) -> tuple[str, str, str]:
    """No arbitrary service, target, attributes, scripts or nested data."""
    if not isinstance(msg, dict) or set(msg) != {"type", "id", "entity_id", "action"}:
        raise ValueError("invalid_command")
    request_id, entity, action = msg["id"], msg["entity_id"], msg["action"]
    if msg["type"] != "command" or not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
        raise ValueError("invalid_command")
    if not entity_allowed(entity, allowed):
        raise ValueError("not_authorized")
    domain = entity.partition(".")[0]
    if not isinstance(action, str) or action not in ACTIONS.get(domain, set()):
        raise ValueError("unsupported_action")
    return domain, action, entity
