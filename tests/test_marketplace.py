"""Simulated receivers only. No requests to network devices."""

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.selve_home_server_2 import (
    SelveCoordinator,
    async_remove_config_entry_device,
)
from custom_components.selve_home_server_2.const import DOMAIN
from custom_components.selve_home_server_2.feedback import MAX_BLANKS, position
from custom_components.selve_home_server_2.identity import gateway_id
from custom_components.selve_home_server_2.server import (
    InvalidAuth,
    SelveError,
    SelveHomeServer,
    parseCommeoRawState,
)

MAC = "00:00:00:00:00:01"
INFO = {"mac": MAC, "mhv": "X", "mfv": "1.0", "name": "Server"}
GATEWAY = {"host": "test.invalid", "password": "simulation"}
STATE = {"position": 100, "run_state": 0, "flags": "0000", "timeout": 0}
A = {
    "sid": "01",
    "type": "CM",
    "deviceType": "00",
    "name": "A",
    "group": "09",
    "state": STATE,
    "eType": "5",
}
B = {**A, "sid": "02", "name": "B", "state": {**STATE, "position": 0}}
GROUP = {
    "sid": "09",
    "type": "SGROUP",
    "sys": "CM",
    "deviceType": "02",
    "name": "VGVzdA==",
}


@pytest.mark.parametrize(
    "props",
    [
        {"timeout": 1},
        {"flags": "0001"},
        {"flags": "0080"},
        {"flags": "-"},
        {"position": "-"},
        {"run_state": 1},
        {"run_state": 2},
        {"run_state": "-"},
    ],
)
def test_bad_feedback(props):
    assert (
        position(parseCommeoRawState({**A, "state": {**STATE, **props}})["state"])
        is None
    )


def test_id():
    assert gateway_id(INFO) == gateway_id({"mac": "00-00-00-00-00-01"})
    for val in ("", "FF:FF:FF:FF:FF:FF", "bad", "000000000000"):
        with pytest.raises(SelveError):
            gateway_id({"mac": val})


def mock_entry(hass, mac=MAC):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=GATEWAY,
        unique_id=gateway_id({"mac": mac}),
        version=1,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def gateway():
    with (
        patch.object(SelveHomeServer, "get_server_info", return_value=INFO) as info,
        patch.object(SelveHomeServer, "request_cmd", return_value=[A, GROUP]) as poll,
        patch.object(SelveHomeServer, "send_command") as send,
        patch.object(SelveCoordinator, "listen", new_callable=AsyncMock),
    ):
        yield info, poll, send


async def start(hass, entry):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


async def test_two_gateways(hass, enable_custom_integrations, gateway):
    info, _, send = gateway
    a = mock_entry(hass)
    await start(hass, a)
    info.return_value = {**INFO, "mac": "00:00:00:00:00:02"}
    b = mock_entry(hass, info.return_value["mac"])
    await start(hass, b)
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    sets = []
    for entry in [a, b]:
        items = er.async_entries_for_config_entry(registry, entry.entry_id)
        assert len(items) > 3
        assert all(x.unique_id.startswith(entry.unique_id + "_") for x in items)
        assert len(dr.async_entries_for_config_entry(devices, entry.entry_id)) == 3
        assert all(x.device_id for x in items)
        sets.append({x.device_id for x in items})
    assert sets[0].isdisjoint(sets[1])
    assert len(hass.states.async_all("cover")) == 4
    a.runtime_data.receive(b'STA:{"sid":"01","state":{"position":20}}')
    assert b.runtime_data.data["01"]["state"]["position"] == 100
    send.assert_not_called()
    for entry in (a, b):
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_repeated_discovery_and_host_change(
    hass, enable_custom_integrations, gateway
):
    info, _, _ = gateway
    entry = mock_entry(hass)
    flow = hass.config_entries.flow
    result = await flow.async_init(
        DOMAIN, context={"source": "user"}, data={**GATEWAY, "host": "another.invalid"}
    )
    assert result["reason"] == "already_configured"
    context = {"source": "reconfigure", "entry_id": entry.entry_id}
    info.return_value = {**INFO, "mac": "00:00:00:00:00:02"}
    result = await flow.async_init(
        DOMAIN, context=context.copy(), data={**GATEWAY, "host": "other.invalid"}
    )
    assert result["reason"] == "wrong_gateway"
    assert entry.data["host"] == GATEWAY["host"]
    info.return_value = INFO
    with patch.object(hass.config_entries, "async_reload", return_value=True):
        result = await flow.async_init(
            DOMAIN, context=context.copy(), data={**GATEWAY, "host": "new.invalid"}
        )
        await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["host"] == "new.invalid"
    assert entry.unique_id == gateway_id(INFO)


async def test_guard_does_not_touch_usb(hass, enable_custom_integrations, gateway):
    _, _, send = gateway
    usb = MockConfigEntry(domain="selve", data={"port": "device"}, unique_id="usb")
    usb.add_to_hass(hass)
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    legacy = MockConfigEntry(
        domain="selve", data=GATEWAY, unique_id="server_test.invalid"
    )
    legacy.add_to_hass(hass)
    with pytest.raises(HomeAssistantError):
        await coord.send_command("09", "moveUp")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["reason"] == "legacy_enabled"
    assert not usb.disabled_by and not legacy.disabled_by
    send.assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_status_and_membership(hass, enable_custom_integrations, gateway):
    _, poll, send = gateway
    entry = mock_entry(hass)
    coord = await start(hass, entry)

    def states():
        return [hass.states.get(x).state for x in ("cover.a", "cover.test")]

    assert states() == ["closed", "closed"]
    poll.return_value = [A, B, GROUP]
    await coord.async_refresh()
    assert states() == ["closed", "open"]
    poll.return_value = [A, GROUP]
    await coord.async_refresh()
    assert states() == ["closed", "unknown"]
    coord.receive(b'STA:{"sid":"01","state":{"timeout":1}}')
    assert states() == ["unknown", "unknown"]
    assert hass.states.get("cover.a").attributes.get("current_position") is None
    send.assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_stale_poll_after_outage(hass, enable_custom_integrations, gateway):
    _, poll, send = gateway
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    poll.side_effect = SelveError("Unavailable")
    await coord.async_refresh()
    assert hass.states.get("cover.a").state == "unavailable"
    poll.side_effect = None
    poll.return_value = [
        {**A, "state": {**STATE, "position": 0, "current": 100, "target": 100}},
        GROUP,
    ]
    for _ in range(3):
        await coord.async_refresh()
        assert hass.states.get("cover.a").state == "unknown"
        assert hass.states.get("cover.test").state == "unknown"
    coord.receive(b'STA:{"sid":"01","state":{"flags":"0000"}}')
    assert hass.states.get("cover.a").state == "unknown"
    coord.receive(b'STA:{"sid":"01","state":{"position":0,"run_state":0}}')
    assert hass.states.get("cover.a").state == "open"
    assert hass.states.get("cover.test").state == "open"
    send.assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_disagreeing_reports(hass, enable_custom_integrations, gateway):
    _, _, send = gateway
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    coord.receive(b'STA:{"sid":"01","state":{"position":40}}')
    await coord.async_refresh()
    assert (
        hass.states.get("cover.a").attributes["position_issue"] == "conflicting_reports"
    )
    assert hass.states.get("cover.test").state == "unknown"
    send.assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("outage", [True, False])
async def test_partial_stop_requires_new_position(
    hass, enable_custom_integrations, gateway, outage
):
    _, poll, send = gateway
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    if outage:
        poll.side_effect = SelveError("Unavailable")
        await coord.async_refresh()
        poll.side_effect = None
        poll.return_value = [{**A, "state": {**STATE, "position": 0}}, GROUP]
        await coord.async_refresh()
    coord.receive(b'STA:{"sid":"01","state":{"run_state":1}}')
    coord.receive(b'STA:{"sid":"01","state":{"run_state":0}}')
    coord.receive(b'STA:{"sid":"01","state":{"flags":"0000"}}')
    assert hass.states.get("cover.a").state == "unknown"
    assert hass.states.get("cover.test").state == "unknown"
    assert (
        hass.states.get("cover.a").attributes["position_issue"]
        == "awaiting_confirmation"
    )
    await coord.async_refresh()
    assert hass.states.get("cover.test").state == ("open" if outage else "closed")
    send.assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("payload", ["null", "[]", "123", '"gggg"'])
async def test_invalid_flags_reject_entire_patch(
    hass, enable_custom_integrations, gateway, payload
):
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    coord.receive(
        ('STA:{"sid":"01","state":{"position":0,"flags":' + payload + "}}").encode()
    )
    assert hass.states.get("cover.a").state == "closed"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_timeout_clear_requires_position(
    hass, enable_custom_integrations, gateway
):
    _, _, send = gateway
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    coord.receive(b'STA:{"sid":"01","state":{"timeout":1}}')
    coord.receive(b'STA:{"sid":"01","state":{"timeout":0}}')
    assert hass.states.get("cover.a").state == "unknown"
    assert hass.states.get("cover.test").state == "unknown"
    coord.receive(b'STA:{"sid":"01","state":{"position":100}}')
    assert hass.states.get("cover.a").state == "closed"
    assert hass.states.get("cover.test").state == "closed"
    send.assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def interrupt_gateway(coord, poll):
    poll.side_effect = SelveError("Unavailable")
    await coord.async_refresh()
    poll.side_effect = None


async def test_open_before_outage_recovers_on_second_poll(
    hass, enable_custom_integrations, gateway
):
    _, poll, send = gateway
    poll.return_value = [A, B, GROUP]
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    item, group = "cover.b", "cover.test"
    assert hass.states.get(item).state == "open"
    await interrupt_gateway(coord, poll)
    assert hass.states.get(item).state == "unavailable"
    await coord.async_refresh()
    assert hass.states.get(item).state == "unknown"
    assert hass.states.get(group).attributes["unknown_count"] == 1
    coord.receive(b'STA:{"sid":"02","state":{"flags":"0000"}}')
    assert hass.states.get(item).state == "unknown"
    await coord.async_refresh()
    assert hass.states.get(item).state == "open"
    assert hass.states.get(item).attributes["current_position"] == 100
    assert hass.states.get(item).attributes.get("position_issue") is None
    assert hass.states.get(group).state == "open"
    assert hass.states.get(group).attributes["unknown_count"] == 0
    send.assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("gap", ["connection", "timeout", "missing"])
async def test_open_recovery_requires_consecutive_polls(
    hass, enable_custom_integrations, gateway, gap
):
    _, poll, send = gateway
    opened = {**B, "state": {**B["state"], "current": 100, "target": 100}}
    poll.return_value = [opened, GROUP]
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    await interrupt_gateway(coord, poll)
    await coord.async_refresh()
    if gap == "connection":
        await interrupt_gateway(coord, poll)
    else:
        poll.return_value = (
            [GROUP]
            if gap == "missing"
            else [{**opened, "state": {**opened["state"], "timeout": 1}}, GROUP]
        )
        await coord.async_refresh()
    poll.return_value = [opened, GROUP]
    await coord.async_refresh()
    assert hass.states.get("cover.b").state == "unknown"
    await coord.async_refresh()
    assert hass.states.get("cover.b").state == "open"
    send.assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    "cause", ["individual", "group", "moving", "conflict", "target", "partial_target"]
)
async def test_no_open_recovery_after_interrupted_motion_or_contradiction(
    hass, enable_custom_integrations, gateway, cause
):
    _, poll, send = gateway
    poll.return_value = [B, GROUP]
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    if cause in ("individual", "group"):
        sid = "02" if cause == "individual" else "09"
        await coord.send_command(sid, "moveDown")
        send.assert_called_once_with(sid, "moveDown")
        send.reset_mock()
        await coord.async_refresh()  # a cached open value while command is outstanding
    if cause == "moving":
        coord.receive(b'STA:{"sid":"02","state":{"run_state":2}}')
    await interrupt_gateway(coord, poll)
    if cause == "partial_target":
        await coord.async_refresh()
        coord.receive(b'STA:{"sid":"02","state":{"target":0}}')
    if cause in ("conflict", "target"):
        change = (
            {"position": 60} if cause == "conflict" else {"target": 0, "current": 100}
        )
        poll.return_value = [{**B, "state": {**B["state"], **change}}, GROUP]
        await coord.async_refresh()
        poll.return_value = [B, GROUP]
    for _ in range(3):
        await coord.async_refresh()
        assert hass.states.get("cover.b").state == "unknown"
        assert hass.states.get("cover.test").state == "unknown"
    coord.receive(b'STA:{"sid":"02","state":{"position":100,"run_state":0}}')
    assert hass.states.get("cover.b").state == "closed"
    send.assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("position", [100, 40])
async def test_changed_position_recovers_after_two_equal_polls(
    hass, enable_custom_integrations, gateway, position
):
    _, poll, send = gateway
    poll.return_value = [B, GROUP]
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    await interrupt_gateway(coord, poll)
    for value in (70, position):
        poll.return_value = [{**B, "state": {**B["state"], "position": value}}, GROUP]
        await coord.async_refresh()
        assert hass.states.get("cover.b").state == "unknown"
    await coord.async_refresh()
    state = hass.states.get("cover.b")
    assert state.attributes["current_position"] == 100 - position
    assert state.state == ("closed" if position == 100 else "open")
    send.assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_command_after_outage_recovers_without_push(
    hass, enable_custom_integrations, gateway
):
    _, poll, _ = gateway
    poll.return_value = [B, GROUP]
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    await interrupt_gateway(coord, poll)
    await coord.async_refresh()
    await coord.send_command("02", "moveDown")
    poll.return_value = [{**B, "state": {**B["state"], "position": 100}}, GROUP]
    await coord.async_refresh()
    assert hass.states.get("cover.b").state == "unknown"
    await coord.async_refresh()
    assert hass.states.get("cover.b").state == "closed"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_single_failed_poll_is_retried(hass, enable_custom_integrations, gateway):
    _, poll, _ = gateway
    poll.return_value = [A, B, GROUP]
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    poll.side_effect = [SelveError("Unavailable"), [A, B, GROUP]]
    await coord.async_refresh()
    assert hass.states.get("cover.a").state == "closed"
    assert hass.states.get("cover.b").state == "open"
    # A closed shutter that turns into zero after a failure stays doubtful.
    zero = {**A, "state": {**STATE, "position": 0}}
    poll.side_effect = [SelveError("Unavailable"), [zero, B, GROUP]]
    await coord.async_refresh()
    assert hass.states.get("cover.a").state == "unknown"
    assert hass.states.get("cover.b").state == "open"
    poll.side_effect = None
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("run_state,expected", [(1, "opening"), (2, "closing")])
async def test_direction(
    hass, enable_custom_integrations, gateway, run_state, expected
):
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    coord.receive(b'STA:{"sid":"01","state":{"run_state":%d}}' % run_state)
    assert hass.states.get("cover.a").state == expected
    assert hass.states.get("cover.test").state == expected
    coord.receive(b'STA:{"sid":"01","state":{"timeout":1}}')
    assert hass.states.get("cover.a").state == "unknown"
    coord.receive(b'STA:{"sid":"01","state":{"timeout":0,"run_state":0,"position":0}}')
    assert hass.states.get("cover.a").state == "open"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_only_stale_devices_can_be_removed(
    hass, enable_custom_integrations, gateway
):
    _, poll, _ = gateway
    poll.return_value = [A, B, GROUP]
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    poll.return_value = [A, GROUP]
    await coord.async_refresh()
    registry = dr.async_get(hass)

    async def removable(identifier):
        device = next(
            d
            for d in dr.async_entries_for_config_entry(registry, entry.entry_id)
            if (DOMAIN, identifier) in d.identifiers
        )
        return await async_remove_config_entry_device(hass, entry, device)

    assert not await removable(coord.gateway)
    assert not await removable(coord.receiver_id("01"))
    assert await removable(coord.receiver_id("02"))
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_rejected_command_starts_reauth(
    hass, enable_custom_integrations, gateway
):
    _, _, send = gateway
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    send.side_effect = InvalidAuth("Access denied")
    with pytest.raises(HomeAssistantError):
        await coord.send_command("01", "moveUp")
    await hass.async_block_till_done()
    assert [f["context"]["source"] for f in hass.config_entries.flow.async_progress()]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_push_messages_outweigh_failed_poll(
    hass, enable_custom_integrations, gateway
):
    _, poll, _ = gateway
    poll.return_value = [A, B, GROUP]
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    poll.side_effect = SelveError("Unavailable")
    with patch("custom_components.selve_home_server_2.monotonic") as clock:
        clock.return_value = 1000
        coord.receive(b'STA:{"sid":"02","state":{"position":20,"target":null}}')
        clock.return_value = 1030
        await coord.async_refresh()
        assert hass.states.get("cover.a").state == "closed"
        assert hass.states.get("cover.b").attributes["current_position"] == 80
        clock.return_value = 1060
        await coord.async_refresh()
        assert hass.states.get("cover.a").state == "unavailable"
    poll.side_effect = None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_new_zero_is_doubtful_after_bridged_failure(
    hass, enable_custom_integrations, gateway
):
    _, poll, _ = gateway
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    coord.receive(b'STA:{"sid":"01","state":{"flags":"0000"}}')
    poll.side_effect = SelveError("Unavailable")
    await coord.async_refresh()
    assert hass.states.get("cover.a").state == "closed"
    poll.side_effect = None
    poll.return_value = [{**A, "state": {**STATE, "position": 0}}, GROUP]
    await coord.async_refresh()
    assert hass.states.get("cover.a").state == "unknown"
    assert await hass.config_entries.async_unload(entry.entry_id)


ALL_FIELDS = (
    '["overload","obstacle","alarm","position","current","target","running_state"]'
)


def push(sid, position, run_state=0, changed='["position"]'):
    return (
        f'STA:{{"sid":"{sid}","state":{{"position":{position},"run_state":{run_state},'
        f'"current":{100 - position},"target":{100 - position},"flags":"0000",'
        f'"timeout":0}},"changed":{changed}}}'
    ).encode()


BLANK = {"position": "-", "run_state": "-", "flags": "-", "timeout": 0}
ZERO = {**STATE, "position": 0, "current": 100, "target": 100}


async def test_gateway_restart_while_closing_is_not_shown_as_open(
    hass, enable_custom_integrations, gateway
):
    """Recorded on a real gateway: its default zero never gets corrected."""
    _, poll, _ = gateway
    poll.return_value = [B, GROUP]
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    coord.receive(push("02", 40, 2))
    poll.return_value = [{**B, "state": BLANK}, GROUP]
    await coord.async_refresh()
    coord.receive(push("02", 0, changed=ALL_FIELDS))
    coord.receive(push("02", 0, changed="[]"))
    poll.return_value = [{**B, "state": ZERO}, GROUP]
    for _ in range(3):
        await coord.async_refresh()
        assert hass.states.get("cover.b").state == "unknown"
    coord.receive(push("02", 100))
    assert hass.states.get("cover.b").state == "closed"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_gateway_restart_while_opening_ends_open(
    hass, enable_custom_integrations, gateway
):
    _, poll, _ = gateway
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    coord.receive(push("01", 60, 1))
    poll.return_value = [{**A, "state": BLANK}, GROUP]
    await coord.async_refresh()
    coord.receive(push("01", 0, changed=ALL_FIELDS))
    assert hass.states.get("cover.a").state == "unknown"
    coord.receive(push("01", 0, changed="[]"))
    assert hass.states.get("cover.a").state == "open"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("blank_poll", [True, False])
async def test_idle_closed_shutter_survives_gateway_restart(
    hass, enable_custom_integrations, gateway, blank_poll
):
    _, poll, _ = gateway
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    if blank_poll:
        poll.return_value = [{**A, "state": BLANK}, GROUP]
        await coord.async_refresh()
        state = hass.states.get("cover.a")
        assert state.state == "closed"
        assert state.attributes["position_issue"] == "refreshing"
        group = hass.states.get("cover.test")
        assert group.state == "closed"
        assert group.attributes["refreshing_count"] == 1
    coord.receive(push("01", 0, changed=ALL_FIELDS))
    poll.side_effect = lambda *_: [{**A, "state": dict(ZERO)}, GROUP]
    for _ in range(3):
        await coord.async_refresh()
    assert hass.states.get("cover.a").state == "closed"
    # A new movement ends the assumption.
    coord.receive(push("01", 80, 1))
    assert hass.states.get("cover.a").state == "opening"
    coord.receive(push("01", 0))
    assert hass.states.get("cover.a").state == "open"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_command_ends_held_position(hass, enable_custom_integrations, gateway):
    _, poll, _ = gateway
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    coord.receive(push("01", 0, changed=ALL_FIELDS))
    poll.side_effect = lambda *_: [{**A, "state": dict(ZERO)}, GROUP]
    await coord.async_refresh()
    assert hass.states.get("cover.a").state == "closed"
    await coord.send_command("01", "moveUp")
    await coord.async_refresh()
    assert hass.states.get("cover.a").state == "unknown"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("end", [0, 100])
async def test_brief_reversal_at_end_stop(
    hass, enable_custom_integrations, gateway, end
):
    """Recorded: the last position arrives with the opposite direction."""
    _, poll, send = gateway
    start_state = {**B["state"], "position": 100 - end}
    poll.return_value = [{**B, "state": start_state}, GROUP]
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    there, back = (1, 2) if end == 0 else (2, 1)
    coord.receive(push("02", 50, there))
    coord.receive(push("02", end, back, '["position","current","running_state"]'))
    coord.receive(push("02", end, 0, '["target","running_state"]'))
    expected = "open" if end == 0 else "closed"
    assert hass.states.get("cover.b").state == expected
    poll.return_value = [{**B, "state": {**B["state"], "position": end}}, GROUP]
    for _ in range(2):
        await coord.async_refresh()
        assert hass.states.get("cover.b").state == expected
    send.assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("cause", ["started", "left", "reset", "command", "outage"])
async def test_end_position_is_not_reused(
    hass, enable_custom_integrations, gateway, cause
):
    """Only an end position measured last in this movement confirms a stop."""
    _, poll, _ = gateway
    poll.return_value = [{**B, "state": {**B["state"], "position": 100}}, GROUP]
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    if cause == "started":
        coord.receive(push("02", 0, 2, '["running_state"]'))
    else:
        coord.receive(push("02", 0, 2))
    if cause == "left":
        coord.receive(push("02", 5, 2))
        coord.receive(push("02", 0, 2, '["running_state"]'))
    if cause == "reset":
        coord.feedback.reset("02")
    if cause == "command":
        coord.feedback.command_started(coord.data, "02")
    if cause == "outage":
        coord.last_push = None  # push messages stopped as well
        await interrupt_gateway(coord, poll)
        poll.return_value = [{**B, "state": dict(ZERO)}, GROUP]
        await coord.async_refresh()
    coord.receive(push("02", 0, 0, '["target","running_state"]'))
    assert hass.states.get("cover.b").state == "unknown"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_fallback_name_is_not_repeated(hass, enable_custom_integrations, gateway):
    _, poll, _ = gateway
    poll.return_value = [{**A, "name": ""}, {**GROUP, "name": ""}]
    entry = mock_entry(hass)
    await start(hass, entry)
    names = {s.attributes["friendly_name"] for s in hass.states.async_all("cover")}
    assert names == {"Receiver 01", "Group 09"}
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_blank_replies_are_bridged_for_a_limited_time(
    hass, enable_custom_integrations, gateway
):
    _, poll, _ = gateway
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    poll.side_effect = lambda *_: [{**A, "state": dict(BLANK)}, GROUP]
    for _ in range(MAX_BLANKS):
        await coord.async_refresh()
        assert hass.states.get("cover.a").state == "closed"
    await coord.async_refresh()
    assert hass.states.get("cover.a").state == "unknown"
    assert hass.states.get("cover.test").state == "unknown"
    coord.receive(push("01", 100))
    assert hass.states.get("cover.a").state == "closed"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("cause", ["zero", "command", "moving", "outage"])
async def test_blank_reply_is_not_bridged_without_a_safe_position(
    hass, enable_custom_integrations, gateway, cause
):
    _, poll, _ = gateway
    entry = mock_entry(hass)
    coord = await start(hass, entry)
    if cause == "command":
        await coord.send_command("01", "moveUp")
    if cause == "moving":
        coord.receive(push("01", 60, 1))
    if cause == "outage":
        await interrupt_gateway(coord, poll)
    poll.side_effect = lambda *_: [{**A, "state": dict(BLANK)}, GROUP]
    await coord.async_refresh()
    if cause == "zero":
        # Without an announced default this may be a real movement.
        assert hass.states.get("cover.a").state == "closed"
        poll.side_effect = lambda *_: [{**A, "state": dict(ZERO)}, GROUP]
        await coord.async_refresh()
    assert hass.states.get("cover.a").state == "unknown"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("cause", ["false", "real", "group", "command", "no_polling"])
async def test_sudden_open_report_needs_confirmation(
    hass, enable_custom_integrations, gateway, cause
):
    """Recorded: a closed shutter was reported open for twenty seconds."""
    _, poll, _ = gateway
    poll.side_effect = lambda *_: [
        {**A, "state": {**ZERO, "position": 100}},
        {**B, "state": dict(ZERO)},
        GROUP,
    ]
    entry = mock_entry(hass)
    if cause == "no_polling":
        hass.config_entries.async_update_entry(entry, options={"disable_polling": True})
    coord = await start(hass, entry)
    if cause == "group":
        coord.receive(push("02", 40, 1))
    if cause == "command":
        await coord.send_command("01", "moveUp")
    changed = '["position","current","target"]'
    coord.receive(push("01", 0, changed=changed))
    coord.receive(push("01", 0, changed=changed))
    state = hass.states.get("cover.a").state
    if cause in ("group", "command", "no_polling"):
        assert state == "open"
    else:
        assert state == "closed"
    if cause == "false":
        await coord.async_refresh()
        assert hass.states.get("cover.a").state == "closed"
        coord.receive(push("01", 100, changed=changed))
        assert hass.states.get("cover.a").state == "closed"
        assert not coord.feedback.doubted
    if cause == "real":
        poll.side_effect = lambda *_: [
            {**A, "state": dict(ZERO)},
            {**B, "state": dict(ZERO)},
            GROUP,
        ]
        await coord.async_refresh()
        state = hass.states.get("cover.a")
        assert state.state == "closed"
        assert state.attributes["position_issue"] == "refreshing"
        await coord.async_refresh()
        assert hass.states.get("cover.a").state == "open"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_damaged_name_keeps_known_name_and_type(
    hass, enable_custom_integrations, gateway
):
    """Recorded: names were damaged for hours, each time for another receiver."""
    _, poll, _ = gateway
    damaged = {**A, "name": "\ufffd\ufffd", "eType": "0"}
    group = {**GROUP, "name": "\ufffd"}

    def parsed(*devices):
        with patch.object(SelveHomeServer, "request_cmd", return_value=[*devices]):
            return SelveHomeServer("test.invalid", "x").get_states()

    states = parsed(A, GROUP)
    assert "damaged" not in states["01"]
    broken = parsed(damaged, group)
    assert broken["01"]["name"] == broken["09"]["name"] == ""

    entry = mock_entry(hass)
    coord = await start(hass, entry)
    poll.return_value = [damaged, group]
    await coord.async_refresh()
    assert coord.data["01"]["name"] == "A"
    assert coord.data["01"]["eType"] == 5
    assert coord.data["09"]["name"] == "Test"
    # The names also survive a restart of Home Assistant.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get("cover.a")
    assert state.attributes["friendly_name"] == "A"
    assert state.attributes["device_class"] == "shutter"
    assert hass.states.get("cover.test").attributes["friendly_name"] == "Test"
    assert await hass.config_entries.async_unload(entry.entry_id)
