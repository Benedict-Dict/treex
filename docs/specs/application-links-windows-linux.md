# Application links on Windows and Linux

- Status: deferred
- Return when: 0.1.0 is published
- Size limit: 150 lines

## Goal
On Windows and Linux, show which folders and files are related to an installed application, as **Applications** already does on macOS. Every link states its evidence, so that people can judge it themselves.

## Scope
Included:
- a list of installed applications with version and size
- links found by one explicit check of an application: program folder, data, settings, caches, background components
- a reason, the check time and the unavailable sources for every result
- the same screens, paging and summaries as on macOS

Not included:
- guessing the source of every folder during a scan, or any confidence level
- the download source of a file
- advice on what is safe to delete, uninstalling, or changing services

## Context
How macOS does it, checked in the code on 2026-12-24:
- A link has a `reason` and no confidence level: exact evidence such as a Bundle ID, an installer receipt or a signed group comes first. Name matches are listed separately and marked "Association unconfirmed".
- `treex/applications/link_matching.py`, `link_folders.py` and `link_report.py` hold the matching, folder breakdown and report. The files ending in `_macos.py` hold the macOS sources. `desktop/distribution.py` leaves the whole package out of the Windows and Linux archives.
- The screens are in `web/macos/`, and the hosts serve them only on macOS (`macOnly` in `web/manifest.json`).

An earlier version guessed a source for every folder, with the levels certain, probable and guess. It was replaced on macOS and never had a collector for Windows or Linux. Do not bring it back.

Possible sources, read on the linked official pages on 2026-12-24. Everything marked as an assumption still needs a check:

| System | Source | What it gives |
|---|---|---|
| Windows | [Uninstall registry key](https://learn.microsoft.com/windows/win32/msi/uninstall-registry-key) in `HKLM` | Values written by Windows Installer, including `InstallLocation`. Assumptions: `HKCU` and `WOW6432Node` hold more entries, and `InstallLocation` is often empty |
| Windows | [`PackageManager`](https://learn.microsoft.com/uwp/api/windows.management.deployment.packagemanager.findpackagesforuser) | Packaged applications. Administrator rights are needed only for another user |
| Windows | [Private `AppData` of packaged applications](https://learn.microsoft.com/windows/msix/desktop/desktop-to-uwp-behind-the-scenes) | One location per user and application. Assumption: it is `%LOCALAPPDATA%\Packages\<family name>` |
| Windows | [`Run` and `RunOnce` keys](https://learn.microsoft.com/windows/win32/setupapi/run-and-runonce-registry-keys) | Programs started at sign-in. Assumption: services and scheduled tasks can be linked by program path too |
| Linux | [`dpkg-query -S`](https://manpages.debian.org/stable/dpkg/dpkg-query.1.en.html), [`rpm -qf`](https://rpm.org/docs/latest/man/rpm.8), [`pacman -Qo`](https://man.archlinux.org/man/pacman.8.en) | The package that owns a file. Assumption: files that applications create in the home folder have no owner |
| Linux | [Flatpak](https://docs.flatpak.org/en/latest/conventions.html) | `~/.var/app/<application ID>` holds the settings, data, cache and state of one application |
| Linux | Snap | Assumption: `~/snap/<name>` holds the data of one application |
| Linux | [XDG folders](https://specifications.freedesktop.org/basedir-spec/latest/) | Where settings, data and caches are by default. The folder names inside do not identify an application |
| Linux | `.desktop` files, systemd user units | Assumption: name and program path |

An exact path or identifier from these sources is evidence. A folder in `AppData` or `~/.config` that only has a similar name is an unconfirmed name match.

## Open questions
- What replaces the Bundle ID as the key of an application, and how are several versions or install formats grouped?
- WinRT is not available through `ctypes` alone. Can the Go launcher collect packaged applications, as the Swift host does for macOS facts, or is the registry enough?
- Which Linux package managers are supported first, and may Treex run their commands or only read their files?
- How long does a check take on a system with thousands of packages?
- Do Windows and Linux ship together?

## Tasks
- [ ] Settle the open questions and check the assumptions on real systems.
- [ ] Separate the shared part of the check and the screens from the macOS sources.
- [ ] Add the sources for each system in `treex/applications/`, with tests on recorded real data.
- [ ] Include the package and the screens in the Windows and Linux archives, and update `verify`.
- [ ] Update `docs/usage.md`, `docs/architecture.md`, the non-goals in `docs/project.md` and the README.

## Done when
- On clean Windows and Linux systems, the check of a known application finds its program and data folders and gives a correct reason for each.
- A folder with only a similar name is marked as unconfirmed.
- Nothing is checked until the user asks for it.
