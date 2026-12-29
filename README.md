# Selve Home Server 2 Integration for Home Assistant

**[archef2000](https://github.com/archef2000) created the original
[Home Assistant integration for SELVE Home Server 2](https://github.com/archef2000/homeassistant-selve-2).**
Konstantin contributed to the original documentation and supplied the entity screenshot below.

This fork builds on their work. It adds native Commeo motor groups, improves
gateway communication and recovery, and includes automated tests.
The [original project's history](https://github.com/archef2000/homeassistant-selve-2/commits/main/)
records the upstream contributions.

[SELVE software and API documentation](https://www.selve.de/service-downloads/downloads/software/)

## No warranty, no support

This is a private hobby project, shared free of charge in case it is useful to
someone. It is not affiliated with or endorsed by SELVE. SELVE and Commeo are
names of their respective owner.

- The software is provided **as is, without warranty of any kind**, as set out
  in the [MIT license](LICENSE). You use it at your own risk. The authors
  accept no liability for damage, malfunction or loss resulting from its use.
- It moves motors. Do not rely on it for safety, burglary protection, or wind,
  frost and storm protection. Watch the shutters when you first try a command
  or an automation, and keep the local controls available.
- There is **no support and no promise of updates or fixes**. Issues and pull
  requests are welcome but may remain unanswered.

## Version 2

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
members report a fully closed position. While all moving members travel in the same
direction, the group shows opening or closing. A timeout or missing feedback
can leave the state unknown. Reload the integration after changing membership.
A group has no position slider. Switch groups and Iveo groups are excluded.

### Feedback limits

The gateway sometimes loses its receiver states while several motors are
moving, for example after a group command. In one measured case it had
restarted. It then reports every receiver as fully open until it
hears from the motor again, and in field tests some of these wrong values
stayed until the next movement. Check the physical shutters before relying on
the reported state or repeating a command.

The integration therefore compares a reported "fully open" with what it knew
before the interruption:

- A shutter that was open and idle, or was last seen opening, is shown as open
  after two matching reports.
- A shutter that was confirmed at another position and idle keeps that
  position if the gateway announced such a reset. A movement that takes place
  while the gateway is down can be missed.
- A shutter that was last seen closing stays unknown until it reports a
  measured position or moves again.

While the gateway collects its states again, it sends no data for some
receivers. An idle shutter then keeps its confirmed position for up to ten
polls, about five minutes, and `position_issue` says `refreshing`. A shutter
that was moving when the data stopped is unknown until it reports again.

If a closed shutter suddenly reports "fully open" and no shutter was moving in
the last minute, the integration waits for two polls to confirm it.

Any other position is accepted after two matching reports. A moving Commeo
motor shows opening or closing without a position. Missing feedback, timeouts
and conflicting reports can make the position unknown. The `position_issue`
attribute names the reason. With polling disabled, recovery depends on
incoming events.

The history of previous samples is held in memory. A cold start cannot distinguish
a plausible but stale gateway snapshot from the real position. Reload after
changing receiver or group configuration. No motor command is ever repeated.
A failed status request is repeated once after three seconds before the
entities become unavailable. They stay available while the gateway still
sends push messages.

## Installation

Home Assistant 2026.10.4 or newer is required.

With Home Assistant 2026.11 or newer, add this repository to the Marketplace.
It is not part of the default catalog, so the Marketplace needs a connected
GitHub account:

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Wuschl0815&repository=homeassistant-selve-2&category=integration)

Alternatively, copy the folder `custom_components/selve_home_server_2` from the
[latest release](https://github.com/Wuschl0815/homeassistant-selve-2/releases)
to `custom_components/` in your configuration directory.

Restart Home Assistant, then add **SELVE Home Server 2** under Settings →
Devices & services. Use **Reconfigure** for manual address changes.
Receivers that no longer exist on the gateway can be deleted on their device
page after a reload.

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
