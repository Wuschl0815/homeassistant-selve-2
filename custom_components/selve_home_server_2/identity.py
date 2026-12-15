"""Gateway identity and read-only detection of the legacy network fork."""

from homeassistant.const import CONF_HOST, CONF_PASSWORD

from .server import SelveError


def gateway_id(info) -> str:
    """Normalize the hardware ID independently of DHCP or URL formatting."""
    mac = info["mac"].strip().lower().replace("-", "").replace(":", "")
    if (
        len(mac) != 12
        or mac in {"0" * 12, "f" * 12}
        or any(c not in "0123456789abcdef" for c in mac)
    ):
        raise SelveError("Invalid gateway identifier")
    return f"server_{mac}"


def legacy_enabled(hass) -> bool:
    """No migration of arbitrary entries from the shared legacy domain."""
    return any(
        entry.disabled_by is None
        and CONF_HOST in entry.data
        and CONF_PASSWORD in entry.data
        and (entry.unique_id or "").startswith("server_")
        for entry in hass.config_entries.async_entries("selve")
    )
