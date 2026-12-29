"""Selve Home Server 2."""

import asyncio
import json
import logging
import socket
from datetime import timedelta
from time import monotonic

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_DISABLE_POLLING,
    CONF_NAME,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    MOTION_WINDOW,
    MULTICAST_GROUP,
    MULTICAST_PORT,
    PLATFORMS,
    PUSH_GRACE,
    RETRY_DELAY,
)
from .feedback import MOTOR_ETYPES, Feedback, is_motor
from .identity import gateway_id, legacy_enabled
from .recovery import LAN_MAC, pin_if_direct, recover, verify
from .server import (
    InvalidAuth,
    SelveError,
    SelveHomeServer,
    SelveStates,
    ServerInfo,
    label_for_e_type,
    parseCommeoRawFlags,
)

_LOGGER = logging.getLogger(__name__)

# After losing its states the gateway reports this for every receiver.
ALL_FIELDS = {
    "overload",
    "obstacle",
    "alarm",
    "position",
    "current",
    "target",
    "running_state",
}
DEFAULT_STATE = {
    "run_state": 0,
    "position": 0,
    "current": 100,
    "target": 100,
    "timeout": 0,
}


def e_type_for_model(model) -> int | None:
    """Reverse the device model written during setup."""
    for e_type in MOTOR_ETYPES:
        if model == f"Commeo {label_for_e_type(e_type)}":
            return e_type
    return None


def is_default(values) -> bool:
    return all(values.get(k) == v for k, v in DEFAULT_STATE.items())


def evidence(changed, values) -> str | None:
    """Tell a measured position from the gateway's default or cached value."""
    if "position" not in values:
        return None
    if not isinstance(changed, list):
        return "fresh"
    if set(changed) == ALL_FIELDS and is_default(values):
        return "reset"
    return "fresh" if "position" in changed else "cached"


def parse_update(packet: bytes, states: SelveStates):
    """Validate a partial receiver update before changing any state."""
    if not packet.startswith((b"STA:", b"EVT:")):
        return None
    try:
        msg = json.loads(packet[4:])
        sid = msg["sid"]
        dev = states[sid]
        patch = msg["state"]
        if dev["type"] != "CM" or not isinstance(patch, dict):
            return None
        values = {
            k: v
            for k, v in patch.items()
            if k in ("flags", "position", "run_state", "current", "target", "timeout")
            # The gateway sends null while it does not know the target.
            and not (v is None and k in ("current", "target"))
        }
        if not values:
            return None
        for key, value in values.items():
            if key == "flags":
                continue
            if key in ("position", "run_state", "timeout") and value == "-":
                continue
            if type(value) is not int or (key == "position" and not 0 <= value <= 100):
                return None
        if "flags" in values:
            values["parsed_flags"] = parseCommeoRawFlags(values)
        return sid, values, evidence(msg.get("changed"), values)
    except (ValueError, TypeError, KeyError, RecursionError):
        return None


async def resolve(hostname: str) -> set[str]:
    """Return the IPv4 addresses push messages may come from."""
    addresses = await asyncio.get_running_loop().getaddrinfo(
        hostname, None, family=socket.AF_INET, type=socket.SOCK_DGRAM
    )
    return {addr[4][0] for addr in addresses}


class SelveCoordinator(DataUpdateCoordinator[SelveStates]):
    def __init__(self, hass, entry, api: SelveHomeServer, info: ServerInfo):
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=None
            if entry.options.get(CONF_DISABLE_POLLING)
            else timedelta(seconds=DEFAULT_UPDATE_INTERVAL),
        )
        self.entry = entry
        self.api = api
        self.info = info
        self.gateway = gateway_id(info)
        self.feedback = Feedback()
        self.recent = {}
        self.listening = False
        self.last_push = None
        self.last_motion = None
        # Last undamaged name and type of each receiver.
        self.labels: dict[str, tuple[str, int | None]] = {}
        self.poll_failed = False

    def receiver_id(self, sid: str) -> str:
        return f"{self.gateway}_{sid}"

    def repair_labels(self, states):
        """Replace a damaged name and type by the last known ones."""
        for sid, device in states.items():
            if not device.pop("damaged", False):
                if device.get("name"):
                    self.labels[sid] = device["name"], device.get("eType")
                continue
            if sid not in self.labels:
                identifier = (DOMAIN, self.receiver_id(sid))
                known = next(
                    (
                        item
                        for item in dr.async_entries_for_config_entry(
                            dr.async_get(self.hass), self.entry.entry_id
                        )
                        if identifier in item.identifiers
                    ),
                    None,
                )
                if known is None or not known.name:
                    continue
                self.labels[sid] = known.name, e_type_for_model(known.model)
            name, e_type = self.labels[sid]
            device["name"] = name
            if e_type is not None and device.get("deviceType") == "00":
                device["eType"] = e_type

    async def send_command(self, sid, command, *args):
        """Refuse duplicate control if the old network integration is re-enabled."""
        if legacy_enabled(self.hass):
            raise HomeAssistantError(
                "Disable the legacy SELVE network integration first"
            )
        if sid not in self.data or (not self.last_update_success and command != "stop"):
            raise HomeAssistantError("Receiver unavailable")
        if command in ("moveDown", "moveUp", "moveTo", "stop"):
            self.feedback.command_started(self.data, sid)
        try:
            await self.hass.async_add_executor_job(
                self.api.send_command, sid, command, *args
            )
        except InvalidAuth:
            self.entry.async_start_reauth(self.hass)
            raise HomeAssistantError("Access denied") from None
        except SelveError:
            raise HomeAssistantError("Gateway did not confirm the command") from None

    async def _poll(self):
        """Read all states. The gateway occasionally drops a single request."""
        try:
            return await self.hass.async_add_executor_job(self.api.get_states)
        except InvalidAuth:
            raise
        except SelveError:
            self.poll_failed = True
            await asyncio.sleep(RETRY_DELAY)
        return await self.hass.async_add_executor_job(self.api.get_states)

    async def _async_update_data(self):
        try:
            states = await self._poll()
        except InvalidAuth:
            self._connection_lost()
            raise ConfigEntryAuthFailed("Access denied") from None
        except SelveError as err:
            # After a restart the gateway rejects requests for some minutes,
            # but already reports its receivers by push.
            if (
                self.data
                and self.last_push is not None
                and monotonic() - self.last_push < PUSH_GRACE
            ):
                return self.data
            self._connection_lost()
            if await recover(self.hass, self.entry):
                self.hass.config_entries.async_schedule_reload(self.entry.entry_id)
            raise UpdateFailed(str(err)) from None
        self.repair_labels(states)
        if self.poll_failed:
            self.poll_failed = False
            self.feedback.retried(states)
        conflicts = set()
        now = monotonic()
        for (sid, key), (ts, value) in list(self.recent.items()):
            dev = states.get(sid)
            if now - ts > 20 or not dev or dev["type"] != "CM":
                del self.recent[sid, key]
            else:
                state = dev["state"]
                if key == "position" and state.get(key) != value:
                    conflicts.add(sid)
                # Never mask a timeout, missing position or moving motor.
                if state.get(key) != "-" and value != "-":
                    state[key] = value
        if any(
            is_motor(dev) and dev["state"].get("run_state") in (1, 2)
            for dev in states.values()
        ):
            self.last_motion = now
        self.feedback.poll(states, conflicts)
        return states

    def _connection_lost(self):
        self.recent.clear()
        for sid in self.feedback.last:
            self.feedback.lost(sid)

    def receive(self, packet):
        if packet.startswith((b"STA:", b"EVT:")):
            self.last_push = monotonic()
        if not (update := parse_update(packet, self.data)):
            return
        sid, values, kind = update
        dev = self.data[sid]
        if kind == "reset" and is_motor(dev):
            self.feedback.reset(sid)
            self.recent.pop((sid, "position"), None)
            if dev["state"].get("run_state") == 0 and sid not in (
                self.feedback.uncertain
            ):
                return
        # In a group some receivers only report their end position. Without any
        # movement in the house a zero may be a default for this one receiver.
        if (
            self.update_interval
            and kind == "fresh"
            and is_motor(dev)
            and is_default(values)
            and (
                self.last_motion is None
                or monotonic() - self.last_motion > MOTION_WINDOW
            )
            and self.feedback.doubt(sid)
        ):
            return
        if self.update_interval:
            if values.get("run_state") in (1, 2):
                self.recent.pop((sid, "position"), None)
            if kind == "fresh":
                self.recent[sid, "position"] = (monotonic(), values["position"])
        if values.get("run_state") in (1, 2):
            self.last_motion = monotonic()
        dev["state"].update(values)
        if is_motor(dev):
            self.feedback.observe(
                sid,
                dev["state"],
                fresh=kind == "fresh",
                partial=True,
                reported=kind is not None,
            )
        # Push traffic must not postpone scheduled polls for other devices.
        self.async_update_listeners()

    async def listen(self):
        loop = asyncio.get_running_loop()
        delay = 1
        while True:
            try:
                sources = await resolve(self.api.hostname)
                resolved = monotonic()
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind(("", MULTICAST_PORT))
                    sock.setsockopt(
                        socket.IPPROTO_IP,
                        socket.IP_ADD_MEMBERSHIP,
                        socket.inet_aton(MULTICAST_GROUP) + socket.inet_aton("0.0.0.0"),
                    )
                    sock.setblocking(False)
                    self.listening = True
                    while True:
                        packet, addr = await loop.sock_recvfrom(sock, 65535)
                        # A host name may point to a new address by now.
                        if (
                            addr[0] not in sources
                            and packet.startswith((b"STA:", b"EVT:"))
                            and monotonic() - resolved > 60
                        ):
                            resolved = monotonic()
                            sources = await resolve(self.api.hostname)
                        if addr[0] in sources:
                            delay = 1
                            self.receive(packet)
            except OSError:
                _LOGGER.warning("Selve UDP unavailable, retrying in %s seconds", delay)
            finally:
                self.listening = False
            await asyncio.sleep(delay)
            delay = min(60, delay * 2)


type SelveConfigEntry = ConfigEntry[SelveCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: SelveConfigEntry) -> bool:
    if legacy_enabled(hass):
        raise ConfigEntryError("Disable the legacy SELVE network integration first")
    host = entry.data[CONF_HOST]
    try:
        api = SelveHomeServer(host, entry.data[CONF_PASSWORD])
        api.expected_mac = entry.data.get(LAN_MAC)
        try:
            info = await hass.async_add_executor_job(verify, api)
        except InvalidAuth:
            raise
        except SelveError:
            if not await recover(hass, entry):
                raise
            api = SelveHomeServer(entry.data[CONF_HOST], entry.data[CONF_PASSWORD])
            api.expected_mac = entry.data[LAN_MAC]
            info = await hass.async_add_executor_job(verify, api)
        if entry.unique_id and gateway_id(info) != entry.unique_id:
            raise ConfigEntryError(
                "Gateway identity changed. Check the configured host."
            )
    except InvalidAuth:
        raise ConfigEntryAuthFailed("Access denied") from None
    except SelveError as err:
        raise ConfigEntryNotReady(str(err)) from None
    if not api.expected_mac and (
        mac := await hass.async_add_executor_job(pin_if_direct, api, info)
    ):
        api.expected_mac = mac
        hass.config_entries.async_update_entry(entry, data={**entry.data, LAN_MAC: mac})
    coordinator = SelveCoordinator(hass, entry, api, info)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    registry = dr.async_get(hass)
    parent = (DOMAIN, coordinator.gateway)
    server = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={parent},
        connections={(dr.CONNECTION_NETWORK_MAC, api.expected_mac)}
        if api.expected_mac
        else set(),
        manufacturer="Selve",
        name=entry.data.get(CONF_NAME) or entry.title,
        model=f"Home Server 2 ({info.get('hwv') or info['mhv']})",
        sw_version=info.get("msv") or info["mfv"],
    )
    for sid, device in coordinator.data.items():
        model = "Iveo Receiver" if device["type"] == "IV" else "Device Group"
        if device["type"] == "CM":
            model = (
                f"Commeo {label_for_e_type(device['eType'])}"
                if device["deviceType"] == "00"
                else "Commeo Sensor"
            )
        registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, coordinator.receiver_id(sid))},
            manufacturer="Selve",
            # Same fallback as the entities, so that it is not shown twice.
            name=device.get("name")
            or f"{'Group' if device['type'] == 'SGROUP' else 'Receiver'} {sid}",
            model=model,
            via_device_id=server.id,
        )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, coordinator.listen(), "Selve UDP")
    return True


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: SelveConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow removing receivers that the gateway no longer reports."""
    coordinator = entry.runtime_data
    known = {coordinator.gateway, *map(coordinator.receiver_id, coordinator.data)}
    return not any((DOMAIN, item) in device.identifiers for item in known)


async def async_unload_entry(hass: HomeAssistant, entry: SelveConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
