# <img src="apt_manager/icon.png" width="48" align="top" alt=""> APT Manager for aaPanel

[![tests](https://github.com/erneywhite/aapanel-apt-manager/actions/workflows/tests.yml/badge.svg)](https://github.com/erneywhite/aapanel-apt-manager/actions/workflows/tests.yml)

[Русская версия](README.ru.md)

A plugin for [aaPanel](https://www.aapanel.com) that manages apt packages from the panel. It checks for and installs system updates, searches, installs and removes packages, and shows the state of unattended-upgrades and Livepatch, so routine server maintenance no longer needs an ssh session.

Before every action the plugin asks apt what exactly it is going to do and shows that in a confirmation dialog. Packages that would be removed are highlighted in red before anything runs.

The interface follows the panel language: Russian when the panel is in Russian, English otherwise.

![Installed packages](docs/screenshots/packages.png)

## Features

### Updates

"Check for updates" runs `apt-get update`, then the plugin lists upgradable packages with their current and new versions. Security updates are marked. You can upgrade everything or only the packages you ticked.

Two kinds of packages are shown separately. Packages kept back by apt need new dependencies or removals, so a plain upgrade skips them; they can be upgraded one at a time, and the dialog shows what apt will add. Updates that Ubuntu is still phasing in will reach the server on their own.

When an upgrade leaves dependencies that nothing needs any more, the plugin offers `autoremove` with the list of packages that will go.

### Packages

Search the repositories and open a package card with its description, dependencies and size. A package can be installed, upgraded, removed, or removed together with its config files.

Recommended packages are not installed by default; there is a checkbox for that, because on a server they are usually dead weight. The "remove with configs" button only appears for packages that actually have config files, and the confirmation dialog lists those files. A plain remove tells you how many config files will stay behind.

Any package can be frozen with `apt-mark hold`, so neither apt nor unattended-upgrades will touch it.

### Installed packages

The full list of installed packages, filterable by: installed manually or pulled in as a dependency, has an update, held, half-installed, and removed but left something behind (the `rc` state). Leftovers are mostly old kernels and can be purged with one button. The list can be sorted by name or by size on disk.

### Cleanup

Everything that can be cleaned up, on one tab with a counter: dependencies nothing needs any more (`autoremove`, with the space it frees), leftovers of removed packages (the `rc` state, usually old kernels), headers of kernels that are no longer installed (often left behind for DKMS and marked as manually installed, so `autoremove` never takes them) and the cache of downloaded `.deb` files in `/var/cache/apt/archives` (`apt-get clean`). Each goes through the same confirmation dialog.

### Jobs

Every action runs as a background job with a live log. You can close the plugin window: the job keeps running, and next time the plugin shows that it is still in progress. Logs of past jobs stay in the history.

### Repositories

All apt sources in both formats (one-line `.list` and deb822 `.sources`) in one view: address, suites, components, signing key, enabled or not. Each entry is marked as official Ubuntu, Ubuntu Pro or third-party, and third-party repositories without `signed-by` are flagged: their packages are accepted if signed by any key in the global trusted keyring, not just the project's own key.

You can switch any entry on or off, edit a source file in place or delete it. Before anything is written, apt itself parses the new sources from a temporary copy; if it reports an error, nothing changes on disk. Every change keeps a copy of the previous files, and the change history has a button to go back. Files written by Ubuntu Pro (`ubuntu-esm-*.sources`) are read-only, since `pro` would overwrite any edits.

A repository flagged as having no key can be bound to its key with one button. The plugin reads the repository's last downloaded signature (no network needed), finds the matching key in the global keyring, copies it to `/etc/apt/keyrings/` and adds `signed-by` to the entries. No new key is ever added; the repository just stops accepting other signatures. The plugin also lists the keys in `/etc/apt/trusted.gpg.d`: who they belong to, which repositories still rely on them, and lets you remove a key that no repository without `signed-by` needs any more. Keys installed by a package (such as `ubuntu-keyring`) are never touched, and a removed key can be brought back from the change history.

The Ubuntu mirror can be switched to a country mirror or your own address. The plugin first tests the mirrors from the server: response time and how fresh their package lists are, taken from the date in `InRelease`. Only the main mirror changes; security updates keep coming from security.ubuntu.com.

### Automatic updates

Shows whether unattended-upgrades is enabled and what it installed recently, the kernel and Livepatch state (whether the running kernel is supported, whether patches are applied, until when the server can go without a reboot) and the enabled Ubuntu Pro services.

There is also a switch that decides whether needrestart restarts services by itself after updates, including the nightly ones from unattended-upgrades. With it on, security fixes in libraries such as libssl take effect right away at the cost of a few seconds of downtime for the affected service. On a production server you will probably turn it off and restart services on your own schedule.

After each job the plugin lists services still running with old libraries, each with its own restart button. "Restart all" restarts them in one go but skips the services that needrestart itself never restarts automatically (dbus, docker, systemd-logind, network managers and others from its `override_rc` list) plus containerd: restarting those can drop sessions, stop containers or cut the network, so a reboot is the safer way to refresh them. They can still be restarted one by one after a confirmation.

## Screenshots

<details>
<summary>Repositories, Auto-updates, Cleanup</summary>

![Repositories](docs/screenshots/repositories.png)

![Auto-updates](docs/screenshots/auto-updates.png)

![Cleanup](docs/screenshots/cleanup.png)

</details>

## What the plugin refuses to do

It will not install `nginx`, `apache2`, `mysql-server`, `mariadb-*`, `php*`, `redis-server` or FTP servers, even when they come in as a dependency of another package. aaPanel builds and runs its own versions of these programs, and the distro packages would fight them for the same ports and paths. For example, `python3-certbot-nginx` pulls in the distro nginx, so installing it is blocked with an explanation. Install such software from the aaPanel app store. Upgrading packages from this list that are already installed is allowed.

It will not remove `openssh-server`, `sudo`, `apt`, `systemd` or the kernel the server is running on, since that can lock you out of the server. If you really need it, do it in a terminal.

`dist-upgrade` and upgrading to a new Ubuntu release are left out on purpose. After those operations a server may fail to boot, and they are better run where you can watch every step.

Adding new third-party repositories is not supported either. That means importing someone's signing key, and the safe way to do it is to compare the key fingerprint with the project's website by hand. Existing repositories can be switched off, edited or removed.

All checks happen on the server: before starting a job it simulates the operation again and re-checks it, so a request that bypasses the UI is blocked as well.

## Installation

Requirements: aaPanel 8, Debian or Ubuntu with systemd. Tested on aaPanel 8.0.8 with Ubuntu 24.04. It should work on Debian too, but I have not tried it there. The Livepatch and Ubuntu Pro section only makes sense on Ubuntu.

1. Download `apt_manager-<version>.zip` from [Releases](https://github.com/erneywhite/aapanel-apt-manager/releases).
2. In aaPanel open App Store → Third-party plugins → Import plugins and choose the archive.
3. The plugin shows up in the app list as APT Manager.

To update, import a newer archive the same way. The panel does not need a restart.

## How it works

Actions call `apt-get` with `DEBIAN_FRONTEND=noninteractive` and `--force-confdef --force-confold`. If you have edited a package's config file, apt keeps your version and puts the new one next to it as `.dpkg-dist`.

Each job is started with `systemd-run` as a separate `apt-manager-<id>` unit, so it does not depend on the panel process. Job logs live in `/www/server/panel/data/apt_manager/jobs/<id>/`; the last 100 jobs are kept.

The plugin never runs two jobs at once and will not start while apt or dpkg is locked by someone else, for example by the nightly unattended-upgrades run. In that case it tells you which process holds the lock.

During plugin jobs needrestart runs in list-only mode (`NEEDRESTART_MODE=l`). The switch on the Automatic updates tab writes the mode for every other apt run to `/etc/needrestart/conf.d/50-apt-manager.conf`. If another file read after it sets the mode, the switch is disabled and the plugin points at that file.

Uninstalling the plugin removes its files, job logs and the needrestart mode file. Packages installed through the plugin stay.

## Development

```
apt_manager/
  apt_core.py          apt logic: output parsing, safety checks, commands, background jobs
  apt_sources.py       apt sources: parsing both formats, edits, validation, backups, mirrors
  apt_keys.py          repository keys: who signed a repository, binding keys, global keyring
  apt_i18n.py          translation of backend messages (Russian source, English dictionary)
  apt_manager_main.py  methods called by the plugin window
  index.html           user interface
  info.json, install.sh, icon.png
tests/                 tests on apt output captured from a real server
tools/build.py         builds the zip for import
```

`apt_core.py` does not depend on aaPanel, so the tests run without the panel. They need Linux:

```bash
python3 -m unittest discover -s tests
```

Build the archive:

```bash
python3 tools/build.py
```

Strings are written in Russian and wrapped in `_()` in Python and `t()` in the interface; `tests/test_i18n.py` fails if any of them has no English translation.

CI runs the tests on Ubuntu 24.04 and uploads the built zip as an artifact.

### Notes for aaPanel plugin authors

aaPanel routes plugin calls by the `action`, `name` and `s` fields of `/plugin?action=a&name=<plugin>&s=<method>`. A POST field with one of those names overrides the route, and the panel answers "Specific parameters are invalid" or "plugin not found". That is why this plugin sends the action as `op` and the package name as `pkg`.

The panel keeps its colours in CSS variables (`--color-primary`, `--color-bg-2`, `--color-text-base`, `--color-border` and others) and switches them under `html.dark`. A plugin that uses them follows the light and dark themes and the user's accent colour for free.

Imported plugin files get mode `600`, and the panel re-reads them on every call, so copying updated files into `/www/server/panel/plugin/<name>/` is enough during development.

## License

MIT, © 2026 Erney White
