"""Native outbound Ada gateway for Home Assistant."""
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .gateway import Gateway


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    gateway = Gateway(hass, entry)
    entry.runtime_data = gateway
    entry.async_on_unload(entry.add_update_listener(_reload))
    gateway.start()
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await entry.runtime_data.stop()
    return True
