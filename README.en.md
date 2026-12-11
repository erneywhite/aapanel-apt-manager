# APT Manager for aaPanel

[Русский](README.md)

An [aaPanel](https://www.aapanel.com) plugin for managing apt packages from the panel: check and install system updates, search, install and remove packages, and keep an eye on unattended-upgrades and Livepatch without opening an ssh session.

Before every action the plugin asks apt what it is going to do and shows it in a confirmation dialog. Packages that would be removed are highlighted in red before anything runs.

The interface is in Russian.

## Features

### Updates

"Check for updates" runs `apt-get update` and lists upgradable packages with current and new versions; security updates are marked. Upgrade everything or only the selected packages. Packages kept back by apt (they need new dependencies) can be upgraded one at a time, and updates that Ubuntu is still phasing in are listed separately. When an upgrade leaves unused dependencies behind, the plugin offers `autoremove` with the list of what will go.

### Packages

Repository search with a package card (description, dependencies, size). Install (recommended packages are off by default), upgrade, remove, or remove together with config files. The second remove button only appears for packages that actually have config files, and the confirmation dialog lists them. Packages can be frozen with `apt-mark hold`.

### Installed packages

The full list with filters: manually installed or pulled in as dependencies, with updates, held, half-installed, and removed packages that left something behind (`rc` state, usually old kernels), which can be purged in one go. Sort by name or size.

### Jobs

Every action runs as a background job with a live log. Closing the window does not stop it, and past job logs stay in the history.

### Automatic updates

unattended-upgrades status and log, kernel and Livepatch state (whether the kernel is supported, applied patches, how long it can run without a reboot) and enabled Ubuntu Pro services. A switch controls whether needrestart restarts services on its own after updates, including the nightly ones: on a production server you usually turn it off and restart services on your own schedule.

## What the plugin refuses to do

It will not install `nginx`, `apache2`, `mysql-server`, `mariadb-*`, `php*`, `redis-server` or FTP servers, even as a dependency of another package. aaPanel builds and runs its own versions of these, and the distro packages would fight them for the same ports and paths. Install them from the aaPanel app store instead. Upgrading such packages that are already installed is allowed.

It will not remove `openssh-server`, `sudo`, `apt`, `systemd` or the running kernel.

`dist-upgrade`, release upgrades and editing `sources.list` are intentionally left out: those belong in a terminal where you can see every step.

All checks run on the server, which re-simulates the operation before starting it, so a direct request that bypasses the UI is blocked too.

## Installation

Requires aaPanel 8 and Debian or Ubuntu with systemd. Tested on aaPanel 8.0.8 and Ubuntu 24.04; Debian has not been tested yet. The Livepatch and Ubuntu Pro section is Ubuntu only.

1. Download `apt_manager-<version>.zip` from [Releases](https://github.com/erneywhite/aapanel-apt-manager/releases).
2. In aaPanel open App Store → Third-party plugins → Import plugins and pick the archive.

To update, import the new archive the same way. No panel restart is needed.

## How it works

Actions run `apt-get` with `DEBIAN_FRONTEND=noninteractive` and `--force-confdef --force-confold`, so config files you have edited are kept and new versions land next to them as `.dpkg-dist`. Each job is started with `systemd-run` as its own `apt-manager-<id>` unit; logs are kept in `/www/server/panel/data/apt_manager/jobs/` (last 100 jobs). The plugin will not start a job while apt or dpkg is locked by another process and tells you which one holds the lock.

During plugin jobs needrestart runs in list mode, and the plugin offers a restart button for each affected service. The switch on the Automatic updates tab writes `/etc/needrestart/conf.d/50-apt-manager.conf`; uninstalling the plugin removes that file.

## Development

`apt_manager/apt_core.py` holds the apt logic and does not depend on aaPanel, so the tests run without the panel (Linux only):

```bash
python3 -m unittest discover -s tests
python3 tools/build.py   # builds dist/apt_manager-<version>.zip
```

A note for other plugin authors: aaPanel routes plugin calls by the `action`, `name` and `s` fields of `/plugin?action=a&name=<plugin>&s=<method>`. A POST field with one of these names overrides the route and the panel answers "Specific parameters are invalid" or "plugin not found".

## License

MIT, © 2026 Erney White
