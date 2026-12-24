# Project

- Purpose: What Treex is, why it exists, who it is for, and what it deliberately is not.
- Read when: starting work in an unfamiliar area, or when a request touches scope, priorities or product principles.
- Update when: goals, principles, scope or terminology change.
- Size limit: 80 lines
- Related: [usage.md](usage.md), [architecture.md](architecture.md), [notes.md](notes.md)

## What it is
Treex is a local disk explorer with its own window on macOS, Windows and Linux. It scans a disk or folder, stores the metadata in SQLite and shows sizes, structure, links and changes between measurements. Each release has ready-made archives.

## Who it is for
People who want to understand what takes up space on their computer and what changed, and who prefer to decide for themselves what to do with it. Everything runs locally without an account or network access.

## Principles
These rules take priority over individual features.

1. **Read only.** Treex writes its own indexes, settings, saved lists and snapshots. It never changes the files, permissions, services or processes it examines.
2. **Explicit measurements only.** Scans, checks and snapshots start on a user action. Navigation, hovering and opening menus use saved data.
3. **Supported facts only.** Show the source, time, reason, limits and gaps. A name match does not prove ownership, and a difference between two snapshots does not prove a cause.
4. **The user decides.** No advice on what is safe to delete, no generated commands, no suggested goals. Summaries contain data only.

## Goals
- Show where disk space goes, with totals that can be compared with system tools.
- Keep the last finished index safe and usable during scans, errors and cancellation.
- Make incomplete data visible instead of presenting it as exact.
- Behave the same on all three systems and stay responsive with millions of entries.
- Work after unpacking an archive, without a separate installer.

## Non-goals
- Deleting, moving or cleaning files.
- Managing services or processes, and background monitoring.
- Reading file contents to find duplicates or changes.
- Sending data anywhere, including to AI services.
- Application links on Windows and Linux in 0.1.0, see the [spec](specs/application-links-windows-linux.md). A native Windows ARM64 build is also postponed.

## Constraints
- The backend uses only the Python 3.11+ standard library. The interface is plain JavaScript without a build step.
- The window relies on the system web component: WKWebView, WebView2 or WebKitGTK.
- Existing indexes, saved paths and snapshots must keep opening without conversion.
- The license is Apache-2.0. New dependencies must be compatible with it and listed in `NOTICE`.
- Builds are not signed with paid certificates. Trust relies on open source code and published checksums.

## Glossary
- **Index**: the SQLite file with the last published scan result.
- **Generation**: one published version of the index, identified by its scan time.
- **Node**: one indexed file, folder, package or link.
- **Package (bundle)**: a macOS folder shown as one item, for example `.app`.
- **Full scan / retry**: a complete walk of the root / a repeated walk of one folder with an access error.
- **Snapshot**: a separate measurement of one folder, stored outside the index.
- **Partial**: a total that does not include some failed or skipped items.
- **Allocated / logical size**: space taken on disk / sum of file lengths.
- **Saved**: the user's list of paths, called "review" in the code.
- **Application links**: files and folders that may be related to a macOS application, each with a reason.
- **Host**: the native program that owns the window. **Backend**: the Python process behind it.
