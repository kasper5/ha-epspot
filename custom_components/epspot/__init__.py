"""Unofficial EPspot integration. No automatic charging actions."""
import asyncio
from datetime import datetime
import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_USERNAME, CONF_PASSWORD, Platform
from homeassistant.exceptions import HomeAssistantError
from homeassistant.core import SupportsResponse
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import Client, ApiError, AuthError
from .const import DOMAIN, CONF_PROVIDER, CONF_PLANT, CONF_OUTLETS, CONF_ENABLE_CONTROLS, CONF_LOCATION
from .coordinator import Coordinator
from .model import OUTLET_RE, parse_outlets, verify_outlet_location_and_name
from .controls import perform_action

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]
ACTION_SCHEMA = vol.Schema({
    vol.Required("outlet_id"): vol.All(str, vol.Match(OUTLET_RE)),
    vol.Required("confirm"): vol.All(bool, vol.In([True])),
})


START_SCHEMA = ACTION_SCHEMA.extend({
    vol.Optional("connection_id"): vol.All(str, vol.Match(r"^[0-9a-f]{32}\Z")),
})


async def async_setup(hass, config):
    async def async_action(call):
        entries = [e for e in hass.config_entries.async_entries(DOMAIN)
                   if e.state == ConfigEntryState.LOADED]
        if len(entries) != 1:
            raise HomeAssistantError("Exactly one EPspot account must be loaded.")
        entry = entries[0]
        if not entry.options.get(CONF_ENABLE_CONTROLS, False):
            raise HomeAssistantError("EPspot experimental controls are disabled.")
        auth_user = await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
        if call.context.user_id and (auth_user is None or not auth_user.is_admin):
            raise HomeAssistantError("Administrator permission is required.")
        c = entry.runtime_data
        outlet_id = call.data["outlet_id"]
        try:
            await perform_action(c, call.service, outlet_id, call.data.get("connection_id"))
        except ValueError as err:
            raise HomeAssistantError(str(err)) from None
        except ApiError:
            raise HomeAssistantError(
                "EPspot action failed or outcome is uncertain. Check the official app before trying again."
            ) from None

    async def async_check_connection(call):
        entries = [e for e in hass.config_entries.async_entries(DOMAIN)
                   if e.state == ConfigEntryState.LOADED]
        if len(entries) != 1:
            raise HomeAssistantError("Exactly one EPspot account must be loaded.")
        try:
            event_time = datetime.fromisoformat(call.data["event_time"].replace("Z", "+00:00"))
            if event_time.tzinfo is None:
                raise ValueError
        except ValueError:
            raise HomeAssistantError("Use an ISO timestamp with time zone.") from None
        return await entries[0].runtime_data.check_connection(event_time)

    async def async_verify_outlets(call):
        entries = [e for e in hass.config_entries.async_entries(DOMAIN)
                   if e.state == ConfigEntryState.LOADED]
        if len(entries) != 1:
            raise HomeAssistantError("Exactly one EPspot account must be loaded.")
        auth_user = await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
        if call.context.user_id and (auth_user is None or not auth_user.is_admin):
            raise HomeAssistantError("Administrator permission is required.")
        c = entries[0].runtime_data
        if not c.location:
            raise HomeAssistantError("Configure a garage location ID first.")
        if c.verification_lock.locked():
            raise HomeAssistantError("Outlet verification is already running.")
        results = []
        async with c.verification_lock:
            for oid, label in c.outlets.items():
                item = {"label": label, "outlet_id": oid, "verified": False}
                try:
                    record = await asyncio.wait_for(c.client.outlet(oid), timeout=5)
                    module = record.get("moduleRequest") or {}
                    if not isinstance(module, dict):
                        module = {}
                    name = module.get("_outletName")
                    if isinstance(name, str):
                        item["actual_name"] = name[:120]
                    if isinstance(record.get("status"), str):
                        item["status"] = record["status"]
                    if record.get("outletId") != oid:
                        raise ValueError("Outlet identity could not be verified")
                    verify_outlet_location_and_name(record, c.location, label)
                    item["verified"] = True
                except AuthError:
                    raise HomeAssistantError("EPspot authentication rejected; check the integration.") from None
                except (ApiError, TimeoutError):
                    item["reason"] = "Could not read outlet details"
                except ValueError as err:
                    item["reason"] = str(err)
                results.append(item)
                await asyncio.sleep(0.25)
        return {"outlets": results,
                "verified_count": sum(r["verified"] for r in results),
                "total": len(results)}

    for service in ("start_charging", "stop_charging"):
        hass.services.async_register(DOMAIN, service, async_action,
                                     schema=START_SCHEMA if service == "start_charging" else ACTION_SCHEMA)
    hass.services.async_register(DOMAIN, "check_connection", async_check_connection,
                                 schema=vol.Schema({vol.Required("event_time"): str}),
                                 supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, "verify_outlets", async_verify_outlets,
                                 schema=vol.Schema({}), supports_response=SupportsResponse.ONLY)
    return True


async def async_setup_entry(hass, entry):
    data = entry.data
    client = Client(async_get_clientsession(hass), data[CONF_USERNAME],
                    data[CONF_PASSWORD], data[CONF_PROVIDER], data[CONF_PLANT])
    outlets = parse_outlets(entry.options.get(CONF_OUTLETS, data[CONF_OUTLETS]))
    location = entry.options.get(CONF_LOCATION, data.get(CONF_LOCATION)) or None
    coordinator = Coordinator(hass, entry, client, outlets, location)
    from homeassistant.helpers.storage import Store
    from homeassistant.util import dt as dt_util
    from .ledger import Ledger
    coordinator.ledger = Ledger(Store(hass, 1, f"epspot_history.{entry.entry_id}"), dt_util.now().tzinfo)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass, entry):
    from homeassistant.helpers.storage import Store
    await Store(hass, 1, f"epspot_history.{entry.entry_id}").async_remove()
