# Pre-publication checklist

- [ ] Obtain explicit permission or an appropriate upstream license covering redistribution of the code, documentation and screenshots. Track the [open request](https://github.com/archef2000/homeassistant-selve-2/issues/1). Keep upstream authorship visible. No release while rights remain unclear.
- [ ] Confirm the GitHub project description, repository topics, working issue tracker and project owner. Recheck `selve_home_server_2` against the catalog and Core before release.
- [ ] Exercise the documented migration and rollback on a non-production HA copy with representative device IDs. Inspect entity and device targets before re-enabling automations.
- [ ] Test real feedback with permission and supervision. Capture event ordering, motion flags and position before and after a loss of connectivity. Compare against visible end positions. Do not record credentials, complete URLs, network IDs or home details. Confirm that conflicting reports remain unknown and that no motion is retried.
- [ ] Run the Marketplace validation workflow on GitHub, including the catalog validator (`hacs/action`, no ignored checks) and `hassfest`. A local test result does not replace those runs. Publish a full GitHub release after review, matching the manifest version.
- [ ] Follow the [catalog guide](https://contributors.home-assistant.io/marketplace/guides/catalog/) to submit to the Marketplace catalog (`hacs/default`). Include links to the release and both successful validation runs.

The fork is maintained on a best-effort basis. Occasional compatibility fixes are possible. There is no commitment to ongoing support.
