"""Native outbound Ada gateway for Home Assistant."""
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .gateway import Gateway
from .protocol import validate_entities

STORE_VERSION = 1


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    # The devices switched on in the Ada app survive restarts here, not in the entry options (changing those reloads the integration).
    store = Store(hass, STORE_VERSION, f"ada.shared.{entry.entry_id}")
    saved = await store.async_load()
    try:
        shared = validate_entities(saved["shared"]) if isinstance(saved, dict) else None
    except (KeyError, ValueError):
        shared = None

    async def save(entities):
        await store.async_save({"shared": entities})

    gateway = Gateway(hass, entry, shared, save)
    entry.runtime_data = gateway
    entry.async_on_unload(entry.add_update_listener(_reload))
    gateway.start()
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await entry.runtime_data.stop()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await Store(hass, STORE_VERSION, f"ada.shared.{entry.entry_id}").async_remove()
