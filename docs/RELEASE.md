# Release checklist

- [x] Upstream license: the original project was published under the MIT license on 15 December 2026. Keep the license text and upstream authorship visible.
- [x] Project description, topics, issue tracker and owner. `selve_home_server_2` does not collide with Core or the catalog. `selve` is used by the USB integration.
- [x] Set up version 2 against a real gateway in an isolated Home Assistant, reading only, and compare all receivers and groups with the running installation.
- [x] Replay recorded messages of normal daily use (movement, end positions, connection loss) through version 2 and compare the result with the reported end positions. Never publish recordings, credentials, network addresses or home details.
## For each release

1. Merge to `main` with the new version in `manifest.json`. The validation workflow has to pass there (`hacs/action` without ignored checks, and `hassfest`).
2. Publish a full GitHub release whose tag matches the manifest version.

The repository has been in the default catalog since 30 December 2026 ([submission](https://github.com/hacs/default/pull/17570), [catalog guide](https://contributors.home-assistant.io/marketplace/guides/catalog/)).
