# Selve Home Server 2 Integration for Home Assistant

**[archef2000](https://github.com/archef2000) created the original
[Home Assistant integration for SELVE Home Server 2](https://github.com/archef2000/homeassistant-selve-2).**
Konstantin contributed to the original documentation and supplied the entity screenshot below.

This fork builds on their work. It adds native Commeo motor groups, improves
gateway communication and recovery, and includes automated tests.
The [original project's history](https://github.com/archef2000/homeassistant-selve-2/commits/main/)
records the upstream contributions.

[SELVE software and API documentation](https://www.selve.de/service-downloads/downloads/software/)

## Development status

This is a pre-release for the Home Server 2 network gateway. The original
project and this fork are available under the [MIT license](LICENSE).
Version 2 has only been tested with simulated devices so far.
See the [release checklist](docs/RELEASE.md). Occasional compatibility updates
may be made as time permits. Ongoing support is not promised.

Version 2 uses `selve_home_server_2`. This keeps it separate from the USB
integration and scopes receiver, sensor, switch and group IDs to each gateway.
Read the [migration and rollback guide](docs/MIGRATION.md) before upgrading.

## Available entities
![Entities](entities.png)

### Native Commeo shutter groups

Motor groups defined on the server appear as additional covers. Open, close
and stop each send one command to the gateway group ID. No scene import or
individual command loop is involved. A receiver can belong to multiple groups.
Avoid targeting both a group and its members in the same automation.

The attributes `member_sids`, `member_count`, `closed_count` and `unknown_count`
summarize the receiver reports. The group is closed only when all known
members report a fully closed position. Movement, timeout or missing feedback
can leave the state unknown. Reload the integration after changing membership.
A group has no position slider. Switch groups and Iveo groups are excluded.

### Feedback limits

In a field test, the gateway reported positions that differed from the
observed shutter positions after a connection loss. Check the physical shutters
before relying on the reported state or repeating a command.

For Commeo motors, missing feedback, timeouts, motion and conflicting reports
can make the position unknown. Inspect the `position_issue` attribute for the
reason. If a motor was already fully open and idle before a connection loss,
two consecutive valid polls confirming that position restore the open state.
With default polling, the second poll is normally 30 seconds after the first
successful one. Partial updates do not count. A pending movement command,
an interrupted movement or conflicting readings block this shortcut.
Any position other than fully open is accepted after two consecutive polls
report the same value. A shutter that was not open before the connection loss
and is reported as fully open needs a new position event or observed motion.
With polling disabled, recovery depends on incoming events.

The history of previous samples is held in memory. A cold start cannot distinguish
a plausible but stale gateway snapshot from the real position. Reload after
changing receiver or group configuration. No motor retry is performed.

## Marketplace

Home Assistant [2026.11 and later](https://www.home-assistant.io/blog/2026/11/04/release-202611)
includes **Settings → Marketplace**. This pre-release is not listed there yet.
The steps below are for local testing.

## Installation for local testing

With Home Assistant 2026.10.4 or newer, place the folder
`custom_components/selve_home_server_2` under `custom_components/`. Restart
Home Assistant, then add **SELVE Home Server 2** under Settings → Devices &
services. Use **Reconfigure** for manual address changes.

Enter a hostname or IP address, optionally with a port. Use an explicit
`https://` URL for a TLS endpoint with a trusted certificate. Bare hosts use HTTP.
Check the model and firmware before completing setup.

### Credentials and network

The gateway API used here sends the password in the `auth` query parameter.
URL encoding is **not encryption**. HTTP exposes the password on the network,
and even with TLS the endpoint or a reverse proxy may log request URLs.
Use a dedicated password on a trusted LAN and disable query logging.
The integration does not follow redirects or downgrade HTTPS to HTTP.

Leave 30-second polling enabled unless you have verified multicast reception
from the gateway (IPv4 239.255.255.250, UDP 1901). Push updates cover Commeo
state fields only. With polling disabled, lost updates can leave stale values.
Diagnostics include only counts and status flags.

### Development

On Python 3.14 install `requirements-test.txt` in a virtual environment and run
`python -m pytest`. The plugin pins Home Assistant 2026.10.4.
For a separate smoke test, install `homeassistant==2026.12.2` and `ftfy==6.2.3`
in another environment and run `python smoke.py` from the repository root.
Both use simulated devices. The smoke test uses a temporary configuration directory.

The validation workflow also runs a smoke test with the latest stable
Home Assistant release on the tenth of each month and on manual dispatch.
The job uses the version published by PyPI and fails if the CI interpreter
must be upgraded.


## Automatic IP address recovery

When using a private IPv4 address on the same LAN, the integration remembers
the gateway MAC after a successful connection if the Linux ARP table confirms
it. Let the integration connect once after upgrading. A DHCP reservation is
still recommended.

Home Assistant DHCP discovery can report a new address for the registered
gateway. On setup or polling failure, the integration also checks the local
ARP table. Recovery requires one unambiguous candidate, a matching TCP
peer MAC before sending credentials, matching SELVE server information
and a successful, nonempty receiver list. It keeps the protocol and port,
updates the existing entry and reconnects. Motor commands are never replayed.

Discovery can take time until the host learns the new address. With polling
disabled, recovery relies on DHCP notifications or a reload. Hostnames,
routed networks, IPv6 and hosts without a readable /proc/net/arp need DNS
or manual configuration. A MAC check helps avoid accidental address reuse.
It does not authenticate a device against spoofing or encrypt HTTP.
