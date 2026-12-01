"""Pure validation helpers for the versioned gateway contract."""
from urllib.parse import urlsplit
import math
import re

DOMAINS = {"light", "switch", "fan", "media_player", "sensor", "binary_sensor",
           "climate", "cover", "vacuum", "humidifier"}
SAFE_COVERS = {"curtain", "blind", "shade"}
MAX_ENTITIES = 200
ENTITY_ID = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+\Z")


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
    return (isinstance(entity_id, str) and entity_id in allowed
            and ENTITY_ID.fullmatch(entity_id) is not None
            and entity_id.partition(".")[0] in DOMAINS)


def validate_entities(values: list[str]) -> list[str]:
    if not isinstance(values, list) or len(values) > MAX_ENTITIES:
        raise ValueError("invalid entities")
    if any(not isinstance(v, str) or not ENTITY_ID.fullmatch(v)
           or v.partition(".")[0] not in DOMAINS for v in values):
        raise ValueError("invalid entities")
    return sorted(set(values))


def safe_attributes(domain, attrs):
    """Fail closed on unknown cover classes and obvious group/proxy targets."""
    return (not attrs.get("entity_id") and
            (domain != "cover" or attrs.get("device_class") in SAFE_COVERS))


def number(value):
    return type(value) in (int, float) and abs(value) <= 1000000 and math.isfinite(value)


def choices(value):
    if not isinstance(value, (list, tuple, set, frozenset)):
        return []
    return sorted({v for v in value if isinstance(v, str) and 0 < len(v) <= 128})[:50]


def capabilities(domain, attrs):
    """Expose only explicit, typed actions; feature bits match HA entity enums."""
    if not safe_attributes(domain, attrs):
        return {}
    f = attrs.get("supported_features", 0)
    # Real entities report an IntFlag subclass (e.g. ClimateEntityFeature), not a plain int.
    f = int(f) if isinstance(f, int) and not isinstance(f, bool) and f >= 0 else 0
    result = {}

    def add(action, key=None, schema=None):
        result[action] = {} if key is None else {key: schema}

    def flag(bit, action, key=None, schema=None):
        if f & bit:
            add(action, key, schema)

    def enum(action, key, attr, bit=None):
        options = choices(attrs.get(attr))
        if options and (bit is None or f & bit):
            add(action, key, {"type": "string", "enum": options})

    def bounds(action, key, lo, hi, integral=False):
        if number(lo) and number(hi) and lo <= hi:
            add(action, key, {"type": "integer" if integral else "number",
                              "minimum": lo, "maximum": hi})

    percent = {"type": "integer", "minimum": 0, "maximum": 100}
    if domain in {"light", "switch", "humidifier"}:
        add("turn_on")
        add("turn_off")
    if domain == "light":
        modes = set(choices(attrs.get("supported_color_modes")))
        if modes & {"brightness", "color_temp", "hs", "xy", "rgb", "rgbw", "rgbww", "white"}:
            add("set_brightness", "brightness_pct", percent)
        if modes & {"hs", "xy", "rgb", "rgbw", "rgbww"}:
            add("set_color", "rgb_color", {"type": "rgb"})
    elif domain == "fan":
        flag(32, "turn_on")
        flag(16, "turn_off")
        flag(1, "set_percentage", "percentage", percent)
        flag(2, "oscillate", "oscillating", {"type": "boolean"})
    elif domain == "climate":
        flag(256, "turn_on")
        flag(128, "turn_off")
        enum("set_hvac_mode", "hvac_mode", "hvac_modes")
        if f & 1:
            bounds("set_temperature", "temperature", attrs.get("min_temp"), attrs.get("max_temp"))
        enum("set_fan_mode", "fan_mode", "fan_modes", 8)
        enum("set_swing_mode", "swing_mode", "swing_modes", 32)
    elif domain == "media_player":
        for bit, action in ((128, "turn_on"), (256, "turn_off"), (16384, "media_play"),
                            (1, "media_pause"), (4096, "media_stop")):
            flag(bit, action)
        flag(4, "volume_set", "volume_level", {"type": "number", "minimum": 0, "maximum": 1})
        flag(8, "volume_mute", "is_volume_muted", {"type": "boolean"})
        enum("select_source", "source", "source_list", 2048)
    elif domain == "cover":
        for bit, action in ((1, "open_cover"), (2, "close_cover"), (8, "stop_cover")):
            flag(bit, action)
        flag(4, "set_cover_position", "position", percent)
    elif domain == "vacuum":
        for bit, action in ((8192, "start"), (4, "pause"), (8, "stop"), (16, "return_to_base")):
            flag(bit, action)
        enum("set_fan_speed", "fan_speed", "fan_speed_list", 32)
    elif domain == "humidifier":
        bounds("set_humidity", "humidity", attrs.get("min_humidity"), attrs.get("max_humidity"), True)
        enum("set_mode", "mode", "available_modes", 1)
    return result


def valid_value(value, schema):
    kind = schema["type"]
    if kind == "boolean":
        return type(value) is bool
    if kind == "string":
        return isinstance(value, str) and value in schema["enum"]
    if kind == "rgb":
        return (isinstance(value, list) and len(value) == 3
                and all(type(x) is int and 0 <= x <= 255 for x in value))
    return (number(value) and (kind != "integer" or type(value) is int)
            and schema["minimum"] <= value <= schema["maximum"])


def validate_command(msg, allowed, attrs):
    """Return an explicitly mapped HA service call, never raw remote data."""
    required = {"type", "id", "entity_id", "action"}
    if not isinstance(msg, dict) or not required <= set(msg) <= required | {"params"}:
        raise ValueError("invalid_command")
    request_id, entity, action = msg["id"], msg["entity_id"], msg["action"]
    if msg["type"] != "command" or not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
        raise ValueError("invalid_command")
    if not entity_allowed(entity, allowed):
        raise ValueError("not_authorized")
    domain = entity.partition(".")[0]
    if not safe_attributes(domain, attrs):
        raise ValueError("not_authorized")
    caps = capabilities(domain, attrs)
    if not isinstance(action, str) or action not in caps:
        raise ValueError("unsupported_action")
    params = msg.get("params", {})
    schema = caps[action]
    if not isinstance(params, dict) or set(params) != set(schema):
        raise ValueError("invalid_parameters")
    if any(not valid_value(params[key], rule) for key, rule in schema.items()):
        raise ValueError("invalid_parameters")
    service = {"set_brightness": "turn_on", "set_color": "turn_on"}.get(action, action)
    return domain, service, {"entity_id": entity, **params}


# Fixed allowlist of display values; never include arbitrary HA attributes.
READINGS = {
    "climate": {"current_temperature", "temperature", "fan_mode", "swing_mode", "hvac_action"},
    "light": {"brightness", "rgb_color"},
    "fan": {"percentage", "oscillating"},
    "media_player": {"volume_level", "is_volume_muted", "source"},
    "cover": {"current_position"},
    "vacuum": {"fan_speed", "battery_level"},
    "humidifier": {"humidity", "current_humidity", "mode"},
}


def readings(domain, attrs):
    result = {}
    for key in READINGS.get(domain, set()):
        v = attrs.get(key)
        if type(v) is bool or number(v) or isinstance(v, str) and len(v) <= 128:
            result[key] = v
        elif key == "rgb_color" and isinstance(v, (list, tuple)) and valid_value(list(v), {"type": "rgb"}):
            result[key] = list(v)
    return result
