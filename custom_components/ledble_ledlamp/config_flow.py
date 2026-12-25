import asyncio
from .ledbleledlamp import LEDBLELEDLamp
from typing import Any

from bluetooth_data_tools import human_readable_name
from homeassistant import config_entries
from homeassistant.const import CONF_MAC
import voluptuous as vol
from homeassistant.helpers.device_registry import format_mac
from homeassistant.data_entry_flow import FlowResult
from homeassistant.core import callback
from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from bluetooth_sensor_state_data import BluetoothData
from home_assistant_bluetooth import BluetoothServiceInfo

from .const import DOMAIN, CONF_DELAY, DEFAULT_DELAY
import logging

LOGGER = logging.getLogger(__name__)
DATA_SCHEMA = vol.Schema({("host"): str})
MANUAL_MAC = "manual"

class DeviceData(BluetoothData):
    def __init__(self, discovery_info) -> None:
        self._discovery = discovery_info
        #LOGGER.debug("Discovered bluetooth devices, DeviceData, : %s , %s", self._discovery.address, self._discovery.name)

    def supported(self):
        return (self._discovery.name or "").lower().startswith("ledble-01")

    def possible(self):
        """Report whether this could be a device whose name did not reach us.

        A garland behind a Bluetooth proxy can advertise no name at all,
        because some batches send the name only in the scan response, so a
        nameless device that we could connect to is worth offering to the
        user rather than hiding.
        """
        if self._discovery.name:
            return False
        return getattr(self._discovery, "connectable", True)

    def address(self):
        return self._discovery.address

    def get_device_name(self):
        """Return the name to store on the config entry."""
        return human_readable_name(
            None, self._discovery.name or "LEDBLE-01", self._discovery.address
        )

    def name(self):
        """Return the label to show in the device picker."""
        if not self._discovery.name:
            return f"Unnamed device ({self._discovery.address})"
        return self.get_device_name()

    def rssi(self):
        return self._discovery.rssi

    def _start_update(self, service_info: BluetoothServiceInfo) -> None:
        """Update from BLE advertisement data."""
        LOGGER.debug("Parsing BLE advertisement data: %s", service_info)
        
class LEDBLELEDLampFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self.mac = None
        self._device = None
        self._instance = None
        self.name = None
        self._discovery_info: BluetoothServiceInfoBleak | None = None
        self._discovered_device: DeviceData | None = None
        self._discovered_devices = []
        self._possible_devices = []

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> FlowResult:
        """Handle the bluetooth discovery step."""
        #LOGGER.debug("Discovered bluetooth devices, step bluetooth, : %s , %s", discovery_info.address, discovery_info.name)
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        device = DeviceData(discovery_info)
        self.context["title_placeholders"] = {"name": device.name()}
        if device.supported():
            self._discovered_devices.append(device)
            return await self.async_step_bluetooth_confirm()
        else:
            return self.async_abort(reason="not_supported")

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Confirm discovery."""
        LOGGER.debug("Discovered bluetooth devices, step bluetooth confirm, : %s", user_input)
        self._set_confirm_only()
        return await self.async_step_user()
    
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the user step to pick discovered device."""
        LOGGER.debug(f"step_user context: {self.context}")
        if user_input is not None:
            if user_input[CONF_MAC] == MANUAL_MAC:
                return await self.async_step_manual()
            self.mac = user_input[CONF_MAC]
            LOGGER.debug(f"MAC address: {self.mac}")
            if "title_placeholders" in self.context.keys() :
                self.name = self.context["title_placeholders"]["name"]
            if 'source' in self.context.keys() and self.context['source'] == 'user':
                LOGGER.debug(f"User context.  discovered devices: {self._discovered_devices}")
                for each in self._discovered_devices + self._possible_devices:
                  LOGGER.debug(f"Address: {each.address()}")
                  if each.address() == self.mac:
                    self.name = each.get_device_name()
            if self.name is None: self.name = "LEDBLE-01-x"
            await self.async_set_unique_id(self.mac, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return await self.async_step_validate()

        current_addresses = self._async_current_ids()
        seen = {dev.address() for dev in self._discovered_devices + self._possible_devices}
        for discovery_info in async_discovered_service_info(self.hass):
            address = discovery_info.address
            if address in current_addresses:
                LOGGER.debug("Device %s is already configured", address)
                continue
            if address in seen:
                LOGGER.debug("Device %s has already been collected", address)
                continue
            device = DeviceData(discovery_info)
            if device.supported():
                seen.add(address)
                self._discovered_devices.append(device)
            elif device.possible():
                seen.add(address)
                self._possible_devices.append(device)

        if not self._discovered_devices and not self._possible_devices:
            return await self.async_step_manual()

        LOGGER.debug(
            "Discovered %s supported and %s possible devices",
            len(self._discovered_devices),
            len(self._possible_devices),
        )

        # Named matches first, then nameless devices, then manual entry.
        mac_dict = { dev.address(): dev.name() for dev in self._discovered_devices }
        mac_dict.update({ dev.address(): dev.name() for dev in self._possible_devices })
        mac_dict[MANUAL_MAC] = "Enter a MAC address manually"
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema(
                {
                    vol.Required(CONF_MAC): vol.In(mac_dict),
                }
            ),
            errors={})

    async def async_step_validate(self, user_input: "dict[str, Any] | None" = None):
        if user_input is not None:
            if "flicker" in user_input:
                if user_input["flicker"]:
                    return self.async_create_entry(title=self.name, data={CONF_MAC: self.mac, "name": self.name})
                return self.async_abort(reason="cannot_validate")
            
            if "retry" in user_input and not user_input["retry"]:
                return self.async_abort(reason="cannot_connect")

        error = await self.toggle_light()

        if error:
            return self.async_show_form(
                step_id="validate", data_schema=vol.Schema(
                    {
                        vol.Required("retry"): bool
                    }
                ), errors={"base": "connect"})
        
        return self.async_show_form(
            step_id="validate", data_schema=vol.Schema(
                {
                    vol.Required("flicker"): bool
                }
            ), errors={})

    async def async_step_manual(self, user_input: "dict[str, Any] | None" = None):
        if user_input is not None:            
            self.mac = user_input[CONF_MAC]
            self.name = user_input["name"]
            await self.async_set_unique_id(format_mac(self.mac), raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return await self.async_step_validate()

        return self.async_show_form(
            step_id="manual", data_schema=vol.Schema(
                {
                    vol.Required(CONF_MAC): str,
                    vol.Required("name"): str
                }
            ), errors={})

    async def toggle_light(self):
        if not self._instance:
            self._instance = LEDBLELEDLamp(self.mac, self.hass)
        try:
            await self._instance.update()
            await self._instance.turn_on()
            await asyncio.sleep(1)
            await self._instance.turn_off()
            await asyncio.sleep(1)
            await self._instance.turn_on()
            await asyncio.sleep(1)
            await self._instance.turn_off()
        except (Exception) as error:
            return error
        finally:
            await self._instance.stop()

    @staticmethod
    @callback
    def async_get_options_flow(entry: config_entries.ConfigEntry):
        return OptionsFlowHandler()

class OptionsFlowHandler(config_entries.OptionsFlow):

    async def async_step_init(self, _user_input=None):
        """Manage the options."""
        return await self.async_step_user()
    
    async def async_step_user(self, user_input=None):
        """Handle a flow initialized by the user."""
        errors = {}
        if user_input is not None:
            return self.async_create_entry(title="", data={CONF_DELAY: user_input[CONF_DELAY]})

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_DELAY,
                        default=self.config_entry.options.get(CONF_DELAY, DEFAULT_DELAY),
                    ): vol.All(int, vol.Range(min=0))
                }
            ), errors=errors
        )
