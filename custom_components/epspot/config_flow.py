"""Configure privately, with writes disabled by default."""
import hashlib
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_USERNAME, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .api import Client, ApiError, AuthError
from .const import DOMAIN, CONF_PROVIDER, CONF_PLANT, CONF_OUTLETS, CONF_ENABLE_CONTROLS, CONF_LOCATION, MAX_INDIVIDUAL_OUTLETS
from .model import parse_outlets, normalized_uuid, location_path, parse_location_status


PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
MULTILINE = TextSelector(TextSelectorConfig(multiline=True))


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        errors = {}
        if user_input is not None:
            data = dict(user_input)
            try:
                data[CONF_USERNAME] = data[CONF_USERNAME].strip()
                if not data[CONF_USERNAME] or not data[CONF_PASSWORD]:
                    raise ValueError("Missing credentials")
                data[CONF_PROVIDER] = normalized_uuid(data[CONF_PROVIDER])
                data[CONF_PLANT] = normalized_uuid(data[CONF_PLANT])
                data[CONF_LOCATION] = (data.get(CONF_LOCATION) or "").strip()
                if data[CONF_LOCATION]:
                    data[CONF_LOCATION] = normalized_uuid(data[CONF_LOCATION])
                outlets = parse_outlets(data[CONF_OUTLETS])
                client = self._client(data)
                await client.sessions()
                await validate_outlet_config(client, outlets, data[CONF_LOCATION])
            except ValueError:
                errors["base"] = "invalid_config"
            except AuthError:
                errors["base"] = "invalid_auth"
            except ApiError:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(hashlib.sha256(data[CONF_USERNAME].casefold().encode()).hexdigest())
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title="EPspot", data=data)
        return self.async_show_form(step_id="user", data_schema=vol.Schema({
            vol.Required(CONF_USERNAME): str,
            vol.Required(CONF_PASSWORD): PASSWORD,
            vol.Required(CONF_PROVIDER): str,
            vol.Required(CONF_PLANT): str,
            vol.Optional(CONF_LOCATION, default=""): str,
            vol.Required(CONF_OUTLETS): MULTILINE,
        }), errors=errors)

    def _client(self, data):
        return Client(async_get_clientsession(self.hass), data[CONF_USERNAME], data[CONF_PASSWORD],
                      data[CONF_PROVIDER], data[CONF_PLANT])

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        errors = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            new_data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            try:
                await self._client(new_data).sessions()
            except AuthError:
                errors["base"] = "invalid_auth"
            except ApiError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(entry, data_updates={
                    CONF_PASSWORD: new_data[CONF_PASSWORD]
                })
        return self.async_show_form(step_id="reauth_confirm",
                                    data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD}),
                                    errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return OptionsFlow()


async def validate_outlet_config(client, outlets, location):
    if location:
        body = await client.location_status(location)
        records = parse_location_status(body, location_path(client.provider, client.plant, location))
        if not set(outlets).issubset(records):
            raise ValueError("An outlet is missing from the requested garage")
    else:
        if len(outlets) > MAX_INDIVIDUAL_OUTLETS:
            raise ValueError("A location ID is required for more than ten outlets")
        first = next(iter(outlets))
        if (await client.outlet(first)).get("outletId") != first:
            raise ApiError("Outlet response mismatch")


class OptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        entry = self.config_entry
        errors = {}
        configured = {
            CONF_ENABLE_CONTROLS: entry.options.get(CONF_ENABLE_CONTROLS, False),
            CONF_LOCATION: entry.options.get(CONF_LOCATION, entry.data.get(CONF_LOCATION, "")),
            CONF_OUTLETS: entry.options.get(CONF_OUTLETS, entry.data[CONF_OUTLETS]),
        }
        if user_input is not None:
            configured.update(user_input)
            configured[CONF_LOCATION] = (user_input.get(CONF_LOCATION) or "").strip()
            try:
                if configured[CONF_LOCATION]:
                    configured[CONF_LOCATION] = normalized_uuid(configured[CONF_LOCATION])
                outlets = parse_outlets(configured[CONF_OUTLETS])
                data = entry.data
                client = Client(async_get_clientsession(self.hass), data[CONF_USERNAME],
                                data[CONF_PASSWORD], data[CONF_PROVIDER], data[CONF_PLANT])
                await validate_outlet_config(client, outlets, configured[CONF_LOCATION])
            except ValueError:
                errors["base"] = "invalid_config"
            except AuthError:
                errors["base"] = "invalid_auth"
            except ApiError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(title="", data=configured)
        return self.async_show_form(step_id="init", data_schema=vol.Schema({
            vol.Required(CONF_ENABLE_CONTROLS, default=configured[CONF_ENABLE_CONTROLS]): bool,
            vol.Optional(CONF_LOCATION, default=configured[CONF_LOCATION]): str,
            vol.Required(CONF_OUTLETS, default=configured[CONF_OUTLETS]): MULTILINE,
        }), errors=errors)
