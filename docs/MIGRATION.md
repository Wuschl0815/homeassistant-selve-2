# Switching from a network installation

This procedure covers previous versions of the Home Server 2 network integration under the `selve` domain. Some older releases used a folder named `selve-2` with that same domain. Version 2 uses `selve_home_server_2`. The [USB integration](https://github.com/Kannix2005/homeassistant-selve) also uses `selve`. Leave USB entries and files untouched. If you have only a USB gateway, this integration does not apply.

## Before changing anything

1. Make a full Home Assistant backup and check that it is available off the device. Retain the old network integration files and gateway credentials privately.
2. In Settings → Devices & services, verify the integration and model for each entry. Record each gateway's address, receiver names, groups, entity IDs, device automations, labels and areas. Check any external dashboards and scripts. The same receiver ID can exist on more than one gateway.
3. Disable automations, scenes triggered by external systems and scheduled actions that could issue commands during the switch. Wait until all motors have stopped. Keep local controls available.
4. Disable **all old Home Server 2 network entries** and verify their entities are unavailable. Keep their configuration for rollback. The new integration blocks setup and commands when it recognizes an enabled network entry from the old domain. This check covers earlier host/password entries with a `server_` ID. It cannot recognize every third-party implementation or another Home Assistant instance.

## Switch and verify

1. Install the separate `custom_components/selve_home_server_2` folder. Never overwrite another `selve` directory. Restart Home Assistant and add **SELVE Home Server 2** for each network gateway. Supply its credentials again. No legacy secrets are copied.
2. Use the new gateway and receiver device pages to compare each device with the inventory. Check the actual shutter positions and group memberships before sending commands. Old entries can still reserve entity names, so verify the entity IDs assigned by HA. In a simulated migration from 1.3.0 on Home Assistant 2026.12.2, HA assigned `cover.west_2` while the disabled entry retained `cover.west`. The same applied to the group.
3. Update automation targets, cards, templates, scenes and device triggers to the new entries. Device identifiers change. Renaming an entity does not transfer a device trigger. Keep the affected automations disabled until every reference has been checked.
4. Test with supervision, one receiver at a time, checking both physical position and HA feedback. Allow groups only when the membership and feedback are confirmed. Avoid overlapping group and receiver targets. An unknown position must never trigger a retry.
5. Re-enable verified automations one by one. Keep the old network entries disabled or remove them after confirming that nothing depends on them.

## Rollback

Disable the affected automations and **all** new network entries first. Check that the new entities are unavailable before re-enabling the old network entries. Revert references to the original IDs or restore the backup. Do not edit HA storage files by hand. No gateway reset or radio pairing is part of this procedure.

## Changing a gateway address later

Use **Reconfigure** on the existing entry and provide the new address and password. The integration checks the gateway MAC before updating the entry. A hardware replacement needs a separate entry.
