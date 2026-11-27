import asyncio
from homeassistant.components import bluetooth
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.components.light import (ColorMode)
from bleak.backends.device import BLEDevice
from bleak.backends.service import BleakGATTCharacteristic, BleakGATTServiceCollection
from bleak.exc import BleakDBusError, BleakError
from bleak_retry_connector import BLEAK_RETRY_EXCEPTIONS as BLEAK_EXCEPTIONS
from bleak_retry_connector import (
    BleakClientWithServiceCache,
    BleakNotFoundError,
    establish_connection,
)
from typing import Any, TypeVar, cast, Tuple
from collections.abc import Callable
from .const import DEFAULT_DELAY
#import traceback
import logging
import colorsys


LOGGER = logging.getLogger(__name__)
EFFECT_0x87 = "Effect 0x87"
EFFECT_0x88 = "Effect 0x88"
EFFECT_0x89 = "Effect 0x89"
EFFECT_0x8a = "Effect 0x8a"
EFFECT_0x8b = "Effect 0x8b"
EFFECT_0x8c = "Effect 0x8c"
EFFECT_0x8d = "Effect 0x8d"
EFFECT_0x8e = "Effect 0x8e"
EFFECT_0x8f = "Effect 0x8f"
EFFECT_0x90 = "Effect 0x90"
EFFECT_0x91 = "Effect 0x91"
EFFECT_0x92 = "Effect 0x92"
EFFECT_0x93 = "Effect 0x93"
EFFECT_0x94 = "Effect 0x94"
EFFECT_0x95 = "Effect 0x95"
EFFECT_0x96 = "Effect 0x96"
EFFECT_0x97 = "Effect 0x97"
EFFECT_0x98 = "Effect 0x98"
EFFECT_0x99 = "Effect 0x99"
EFFECT_0x9a = "Effect 0x9a"
EFFECT_0x9b = "Effect 0x9b"
EFFECT_0x9c = "Effect 0x9c"
EFFECT_0x9d = "Effect 0x9d"

EFFECT_MAP = {
    EFFECT_0x87:    (0x87),
    EFFECT_0x88:    (0x88),
    EFFECT_0x89:    (0x89),
    EFFECT_0x8a:    (0x8a),
    EFFECT_0x8b:    (0x8b),
    EFFECT_0x8c:    (0x8c),
    EFFECT_0x8d:    (0x8d),
    EFFECT_0x8e:    (0x8e),
    EFFECT_0x8f:    (0x8f),
    EFFECT_0x90:    (0x90),
    EFFECT_0x91:    (0x91),
    EFFECT_0x92:    (0x92),
    EFFECT_0x93:    (0x93),
    EFFECT_0x94:    (0x94),
    EFFECT_0x95:    (0x95),
    EFFECT_0x96:    (0x96),
    EFFECT_0x97:    (0x97),
    EFFECT_0x98:    (0x98),
    EFFECT_0x99:    (0x99),
    EFFECT_0x9a:    (0x9a),
    EFFECT_0x9b:    (0x9b),
    EFFECT_0x9c:    (0x9c),
    EFFECT_0x9d:    (0x9d)
}

EFFECT_LIST = sorted(EFFECT_MAP)
EFFECT_ID_NAME = {v: k for k, v in EFFECT_MAP.items()}

NAME_ARRAY = ["LEDBLE-01"]
WRITE_CHARACTERISTIC_UUIDS = ["0000ffe1-0000-1000-8000-00805f9b34fb"]
TURN_ON_CMD  = [bytearray.fromhex("7e ff 04 01 ff ff ff ff ef")]
TURN_OFF_CMD = [bytearray.fromhex("7e ff 04 00 ff ff ff ff ef")]
DEFAULT_ATTEMPTS = 3
# BlueZ needs time to finish tearing a link down before it will let us
# reconnect.  A quarter of a second isn't enough and all three attempts end up
# failing inside a second.
BLEAK_BACKOFF_TIME = 1.0
# These controllers drop the connection if you hammer them with back to back
# writes, so leave a small gap between packets.
WRITE_GAP = 0.1
RETRY_BACKOFF_EXCEPTIONS = (BleakDBusError)

WrapFuncType = TypeVar("WrapFuncType", bound=Callable[..., Any])

def retry_bluetooth_connection_error(func: WrapFuncType) -> WrapFuncType:
    async def _async_wrap_retry_bluetooth_connection_error(
        self: "LEDBLELEDLamp", *args: Any, **kwargs: Any
    ) -> Any:
        attempts = DEFAULT_ATTEMPTS
        max_attempts = attempts - 1

        for attempt in range(attempts):
            try:
                return await func(self, *args, **kwargs)
            except BleakNotFoundError:
                # The lock cannot be found so there is no
                # point in retrying.
                raise
            except RETRY_BACKOFF_EXCEPTIONS as err:
                if attempt >= max_attempts:
                    LOGGER.debug(
                        "%s: %s error calling %s, reach max attempts (%s/%s)",
                        self.name,
                        type(err),
                        func,
                        attempt,
                        max_attempts,
                        exc_info=True,
                    )
                    raise
                LOGGER.debug(
                    "%s: %s error calling %s, backing off %ss, retrying (%s/%s)...",
                    self.name,
                    type(err),
                    func,
                    BLEAK_BACKOFF_TIME,
                    attempt,
                    max_attempts,
                    exc_info=True,
                )
                await asyncio.sleep(BLEAK_BACKOFF_TIME)
            except BLEAK_EXCEPTIONS as err:
                if attempt >= max_attempts:
                    LOGGER.debug(
                        "%s: %s error calling %s, reach max attempts (%s/%s): %s",
                        self.name,
                        type(err),
                        func,
                        attempt,
                        max_attempts,
                        err,
                        exc_info=True,
                    )
                    raise
                LOGGER.debug(
                    "%s: %s error calling %s, retrying  (%s/%s)...: %s",
                    self.name,
                    type(err),
                    func,
                    attempt,
                    max_attempts,
                    err,
                    exc_info=True,
                )

    return cast(WrapFuncType, _async_wrap_retry_bluetooth_connection_error)


class LEDBLELEDLamp:
    def __init__(self, address, hass, delay: int = DEFAULT_DELAY) -> None:
        self.loop = asyncio.get_running_loop()
        self._mac = address
        self._hass = hass
        self._delay = delay
        self._device: BLEDevice | None = None
        self._device = bluetooth.async_ble_device_from_address(self._hass, address)
        if not self._device:
            raise ConfigEntryNotReady(
                f"You need to add bluetooth integration (https://www.home-assistant.io/integrations/bluetooth) or couldn't find a nearby device with address: {address}"
            )
        self._connect_lock: asyncio.Lock = asyncio.Lock()
        self._operation_lock: asyncio.Lock = asyncio.Lock()
        self._last_write = 0.0
        self._client: BleakClientWithServiceCache | None = None
        self._disconnect_timer: asyncio.TimerHandle | None = None
        self._cached_services: BleakGATTServiceCollection | None = None
        self._expected_disconnect = False
        self._is_on = None
        self._rgb_color = None
        self._brightness = 255
        self._effect = None
        self._effect_speed = 0x64
        self._color_mode = ColorMode.RGB
        self._write_uuid = None
        self._turn_on_cmd = None
        self._turn_off_cmd = None
        self._model = self._detect_model()
        
        LOGGER.debug(
            "Model information for device %s : ModelNo %s. MAC: %s",
            self._device.name,
            self._model,
            self._mac,
        )

    def _detect_model(self):
        # A device seen through a Bluetooth proxy can arrive without a name,
        # because some batches only put the name in the scan response, so
        # self._device.name may be None here.
        device_name = (self._device.name or "").lower()
        for x, name in enumerate(NAME_ARRAY):
            if device_name.startswith(name.lower()):
                self._turn_on_cmd = TURN_ON_CMD[x]
                self._turn_off_cmd = TURN_OFF_CMD[x]
                return x
        # No usable name. Every known device speaks the same protocol, so fall
        # back to the first model rather than leaving the commands unset.
        LOGGER.debug(
            "No model name for device %s, falling back to model 0", self._mac
        )
        self._turn_on_cmd = TURN_ON_CMD[0]
        self._turn_off_cmd = TURN_OFF_CMD[0]
        return 0

    async def _write(self, data: bytearray):
        """Send command to device and read response."""
        # Serialise operations so the disconnect timer can't fire between
        # connecting and writing, and so callers issuing several commands in a
        # row don't interleave.
        async with self._operation_lock:
            await self._ensure_connected()
            await self._write_while_connected(data)

    async def _write_while_connected(self, data: bytearray):
        if self._write_uuid is None:
            # Reachable now that the user can pick a nameless device from the
            # list, which may turn out not to be a LEDBLE-01 at all.
            raise BleakError(
                f"{self.name}: no write characteristic, so this is probably not a LEDBLE-01"
            )
        gap = self._last_write + WRITE_GAP - self.loop.time()
        if gap > 0:
            await asyncio.sleep(gap)
        # Take our own reference *after* the sleep.  The disconnect callback
        # sets self._client to None, and it can fire while we're waiting out
        # the write gap.  Raise a BleakError rather than tripping over None so
        # the retry decorator reconnects and resends.
        client = self._client
        write_uuid = self._write_uuid
        if client is None or not client.is_connected or write_uuid is None:
            raise BleakError(f"{self.name}: Disconnected before write")
        LOGGER.debug(f"Writing data to {self.name}: {data.hex()}")
        try:
            await client.write_gatt_char(write_uuid, data, False)
        finally:
            self._last_write = self.loop.time()
    
    @property
    def mac(self):
        return self._device.address

    @property
    def name(self):
        return self._device.name or f"{NAME_ARRAY[0]} {self._mac}"

    @property
    def rssi(self):
        return self._device.rssi

    @property
    def is_on(self):
        return self._is_on

    @property
    def brightness(self):
        return self._brightness 

    @property
    def rgb_color(self):
        return self._rgb_color

    @property
    def effect_list(self) -> list[str]:
        return EFFECT_LIST

    @property
    def effect(self):
        return self._effect
    
    @property
    def color_mode(self):
        return self._color_mode

    @retry_bluetooth_connection_error
    async def set_rgb_color(self, rgb: Tuple[int, int, int], brightness: int | None = None):
        self._rgb_color = rgb
        if brightness is None:
            if self._brightness is None:
                self._brightness = 255
            else:
                brightness = self._brightness
        brightness_percent = int(brightness * 100 / 255)
        # RGB packet
        rgb_packet = bytearray.fromhex("7e ff 05 03")
        rgb_packet.append(rgb[0])
        rgb_packet.append(rgb[1])
        rgb_packet.append(rgb[2])
        rgb_packet.extend([0xff,0xef])
        await self._write(rgb_packet)

    async def set_brightness_local(self, value: int):
        if value is None:
            value = 255
        self._brightness = value
        brightness_percent = int(value * 100 / 255)
        brightness_packet = bytearray.fromhex("7e ff 01")
        brightness_packet.append(brightness_percent)
        brightness_packet.extend([0, 0xff, 0xff, 0xff, 0xff, 0xef])
        await self._write(brightness_packet)

    @retry_bluetooth_connection_error
    async def set_effect(self, effect: str):
        if effect not in EFFECT_LIST:
            LOGGER.error("Effect %s not supported", effect)
            return
        self._effect = effect
        effect_packet = bytearray.fromhex("7e ff 03")
        effect_id = EFFECT_MAP.get(effect)
        LOGGER.debug('Effect ID: %s', effect_id)
        LOGGER.debug('Effect name: %s', effect)
        effect_packet.append(effect_id)
        effect_packet.extend([0x03, 0xff, 0xff, 0xff, 0xef])
        await self._write(effect_packet)

    @retry_bluetooth_connection_error
    async def turn_on(self):
        await self._write(self._turn_on_cmd)
        self._is_on = True

    @retry_bluetooth_connection_error
    async def turn_off(self):
        await self._write(self._turn_off_cmd)
        self._is_on = False

    @retry_bluetooth_connection_error
    async def update(self):
        LOGGER.debug("%s: Update in ledble-ledlamp called", self.name)
        # I dont think we have anything to update

    async def _ensure_connected(self) -> None:
        """Ensure connection to device is established."""
        if self._connect_lock.locked():
            LOGGER.debug(
                "%s: Connect/disconnect already in progress, waiting for it to complete",
                self.name,
            )
            # Actually wait for it.  Otherwise we can sail past the check below
            # while a disconnect is in flight and hand out a dying client.
            async with self._connect_lock:
                pass
        if self._client and self._client.is_connected:
            self._reset_disconnect_timer()
            return
        async with self._connect_lock:
            # Check again while holding the lock
            if self._client and self._client.is_connected:
                self._reset_disconnect_timer()
                return
            LOGGER.debug("%s: Connecting", self.name)
            client = await establish_connection(
                BleakClientWithServiceCache,
                self._device,
                self.name,
                self._disconnected,
                cached_services=self._cached_services,
                ble_device_callback=lambda: self._device,
            )
            LOGGER.debug("%s: Connected", self.name)
            resolved = self._resolve_characteristics(client.services)
            if not resolved:
                # Try to handle services failing to load
                #resolved = self._resolve_characteristics(await client.get_services())
                resolved = self._resolve_characteristics(client.services)
            self._cached_services = client.services if resolved else None

            self._client = client
            # Treat the connection as a write for gap purposes so the first
            # packet doesn't land before the link has settled.
            self._last_write = self.loop.time()
            self._reset_disconnect_timer()

    def _resolve_characteristics(self, services: BleakGATTServiceCollection) -> bool:
        """Resolve characteristics."""
        for characteristic in WRITE_CHARACTERISTIC_UUIDS:
            if char := services.get_characteristic(characteristic):
                self._write_uuid = char
                break
        return bool(self._write_uuid)

    def _reset_disconnect_timer(self) -> None:
        """Reset disconnect timer."""
        if self._disconnect_timer:
            self._disconnect_timer.cancel()
        self._expected_disconnect = False
        if self._delay is not None and self._delay != 0:
            LOGGER.debug(
                "%s: Configured disconnect from device in %s seconds",
                self.name,
                self._delay
            )
            self._disconnect_timer = self.loop.call_later(self._delay, self._disconnect)

    def _disconnected(self, client: BleakClientWithServiceCache) -> None:
        """Disconnected callback."""
        # Only tear down our state if this is the client we're actually holding,
        # otherwise a late callback would clobber a newer connection.
        if client is self._client:
            if self._disconnect_timer:
                self._disconnect_timer.cancel()
                self._disconnect_timer = None
            self._client = None
            self._write_uuid = None
        if self._expected_disconnect:
            LOGGER.debug("%s: Disconnected from device", self.name)
            return
        LOGGER.warning("%s: Device unexpectedly disconnected", self.name)

    def _disconnect(self) -> None:
        """Disconnect from device."""
        self._disconnect_timer = None
        asyncio.create_task(self._execute_timed_disconnect())

    async def stop(self) -> None:
        """Stop the LEDBLE."""
        LOGGER.debug("%s: Stop", self.name)
        await self._execute_disconnect()

    async def _execute_timed_disconnect(self) -> None:
        """Execute timed disconnection."""
        if self._operation_lock.locked():
            LOGGER.debug(
                "%s: Operation in progress, deferring timed disconnect",
                self.name,
            )
            self._reset_disconnect_timer()
            return
        LOGGER.debug(
            "%s: Disconnecting after timeout of %s",
            self.name,
            self._delay
        )
        await self._execute_disconnect()

    async def _execute_disconnect(self) -> None:
        """Execute disconnection."""
        async with self._connect_lock:
            if self._disconnect_timer:
                self._disconnect_timer.cancel()
                self._disconnect_timer = None
            client = self._client
            self._expected_disconnect = True
            self._client = None
            self._write_uuid = None
            if client and client.is_connected:
                await client.disconnect()
            LOGGER.debug("%s: Disconnected", self.name)
    