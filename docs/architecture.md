# Architecture

- Purpose: How Treex is structured: components, boundaries, data flow and the key technical choices.
- Read when: changing structure, scanning, storage or platform integration, or when unsure where something belongs.
- Update when: a component, boundary, data flow or key technical choice changes.
- Size limit: 150 lines
- Related: [project.md](project.md), [usage.md](usage.md), [notes.md](notes.md)

## Overview
Treex has three parts. A small native **host** opens the window, a shared **web interface** draws the screens, and a Python **backend** scans the disk and answers requests. The host starts the backend as a child process and passes JSON lines through its stdin and stdout. There is no network port. The backend writes the scan result to a SQLite index, and every screen reads from that file.

## Where things live

| Path | Responsibility |
|---|---|
| `treex/cli/` | Backend entry point: reads requests, sends replies, locks the data folder |
| `treex/api/` | Routes, parameter checks, the running scan (`scan_jobs.py`), preferences, the list of interface files (`assets.py`) |
| `treex/scanning/` | Full scan, folder retry, atomic publication, command-line scanner |
| `treex/indexing/` | Folder walk, size and hard link totals, index schema, path encoding |
| `treex/platforms/` | File metadata, hidden files, exclusions, volumes, file locks and showing a file for each system; `Info.plist` on macOS |
| `treex/storage/` | Index queries, scan comparison, snapshots, saved paths and free space |
| `treex/applications/` | Application catalog and links, macOS only |
| `web/app.js`, `web/app/` | Connects the screens; index state, current view and language |
| `web/views/`, `web/macos/` | One module per screen; application links for macOS |
| `web/tree/` | Tree loading, navigation history, layout, zoom and pan |
| `web/ui/`, `web/services/`, `web/shared/` | Common controls and commands; backend client, page cache and summaries; formatting and translations |
| `web/styles/`, `web/assets/`, `web/manifest.json` | Styles, icons, and the allowlist of files a host may serve |
| `desktop/` | Hosts, packaging and release checks, see below |
| `.github/workflows/` | `ci.yml` tests pull requests and `main`; `release.yml` builds the archives, for a tag also a draft release |
| `LICENSE`, `NOTICE` | Project license; attribution and licenses of bundled components. Both ship in every archive |
| `scripts/dev.py` | One entry point for running, testing, building and verifying |
| `tests/` | Python and JavaScript unit tests, browser scenarios, visual tests in `visual/`. Their reference screenshots stay local |

Files in `desktop/`:

| Path | Contents |
|---|---|
| `build.py`, `toolchain.py`, `requirements-build.txt` | Build command, verified downloads, pinned PyInstaller |
| `macos/` | AppKit window with WKWebView in Swift, `Info.plist`, `build_macos.py` and publication into `dist/` |
| `windows/` | Launcher and WebView2 window in Go, their tests, `build_windows.py` |
| `linux/` | GTK window with WebKitGTK, its launcher, `build_linux.py` |
| `backend.py`, `distribution.py`, `verify.py`, `make-icon.swift`, `app-icon.svg` | Shared: macOS and Windows backend entry, file selection, archive checks, icon |

Generated folders are ignored by Git: `dist/` holds archives and the local app with its data, `build/macos`, `build/windows` and `build/linux` hold build tools and caches that can be downloaded again, `.tmp/` holds scratch files and `data/` holds indexes made from the command line.

## Data flow

```text
click in web/  ->  host in desktop/  ->  treex/cli  ->  treex/api
                                                         |-- read:  treex/storage   -> index.sqlite
                                                         '-- scan:  treex/scanning  -> new index.sqlite
```

1. The interface sends a request through the web component's message channel. The page numbers the request on Windows and Linux, the host on macOS. The host then writes one JSON line to the backend.
2. Requests run one at a time. Scan status and cancel are answered out of turn so they stay responsive during slow queries. Requests without an `id` keep strict order.
3. A scan runs in its own thread. It walks folders, writes a temporary SQLite file, builds query indexes and compares the result with the previous full scan.
4. The finished file replaces the old index in one step. After an error or cancellation it is discarded.
5. The interface reloads metadata and finds the open folder by path, because node IDs change with every full scan.

## Data files
Stored in `Treex Data` next to the program, or in `~/Library/Application Support/Treex` on macOS if that folder is missing or not writable.

- `index.sqlite`: nodes, metadata, macOS package facts and the last comparison. Schema version 5. Versions 1–5 open without conversion.
- `index.sqlite.review.sqlite`: saved paths, path checks, folder snapshots and free space. It survives index replacement.
- `.index.sqlite.treex-XXXXXXXX`: the working file of a scan. The lock on the `.work` file next to it shows that the scan is alive; without the lock the next scan deletes both. `.index.sqlite.treex-publish.lock` serializes publication.
- `preferences.json`, `window.json`: interface settings; window size on Windows and Linux. macOS keeps the window size in the user defaults.
- `.treex.lock`: prevents two windows from using one folder. `.runtime/` on Windows holds the unpacked runtime of the current session, the WebView2 profile and `launcher.lock`, which allows one launcher per folder.

## Boundaries
- `web/` never touches the file system. It only sends requests to the backend, except clipboard and window commands handled by the host.
- `treex/api` and `treex/cli` contain no SQL. Index queries for the screens belong in `treex/storage`, those for application links in `treex/applications`. `treex/indexing` and `treex/scanning` use SQL to write, publish and retry an index.
- `treex/indexing` does not depend on `scanning`, `storage` or `api`. Scans and snapshots share it.
- System-specific calls belong in `treex/platforms` or, for application links, `treex/applications`. Other modules use `treex.platforms.filesystem`.
- Only explicit actions may touch the examined disk. Navigation reads the index and Treex's own files.
- Screens do not import each other. `web/app.js` connects them.
- A host opens only its own page address, serves only files from the manifest and blocks network connections with a content security policy.
- A new interface file must be added to `web/manifest.json`, or the hosts will not serve it.

## External dependencies
- Backend: Python standard library only.
- Windows host: `go-webview2` and the system WebView2 Runtime.
- Linux host: the distribution's Python, PyGObject, GTK 3 and WebKitGTK 4.1. The window runs outside the bundled Python so that it uses matching system libraries.
- Builds: PyInstaller for macOS and Linux, embedded Python and `go-winres` for Windows. PyInstaller cannot build for another system, so on a Mac Linux archives are built in a container and the Intel app runs its tools through Rosetta. On an Intel Mac the Apple silicon app is built with a Python that contains both architectures.
- Tests: Node.js, Playwright and Chromium.

## Key technical choices

**Scanning**
- The walk is iterative, so deep trees do not hit the recursion limit. On POSIX, folders are opened relative to their parent with `O_NOFOLLOW`, which prevents following a swapped link.
- Hard links count once per subtree. Unreadable and vanished entries stay in the index with an error.
- Packages are walked for their size but stored as one node unless `--follow-bundles` is set.
- For a scan of `/`, the physical `/System/Volumes/Data` path and service volumes are excluded to avoid counting data twice.
- Windows uses Win32 through `ctypes`. Reparse points are marked and not entered.
- File names that are not valid UTF-8 are stored as original bytes and displayed as `\xNN`.

**Publication and consistency**
- Every read request belongs to an index generation. A request for an older generation gets `index_changed` instead of mixed data.
- Treex replaces only files marked as its own index. A lock and a generation check stop two scans from overwriting each other.
- Once saving begins, cancellation no longer applies, so a finished scan is never reported as cancelled.
- Without hard links, as on exFAT, the first index reserves its name with an empty file before the finished file replaces it.
- A volume can get another device number after a restart. Saved paths ignore it. Retries, comparisons and snapshots map the old number to the new one when the volume or folder is otherwise the same.
- Windows cannot rename over an open database, so replacement waits for Treex's own readers.

**Reading and comparison**
- Query indexes are built only during a full scan. Older index files stay unchanged and may be slower.
- Totals for the "more" card and recent pages are cached per generation. Failed requests are not cached.
- Partial marks come from all recorded errors, independently of the current filters.
- Snapshots are stored outside the index. Comparisons use metadata only.
- Application links are collected once per check. Paging and both summary formats use that same report. For new indexes, an unchanged `Info.plist` is recognized by its file attributes and not read again.

**Interface**
- System web components keep the archives small and receive security updates with the system.
- English is the default language. Russian is a saved user choice. All interface text lives in `web/shared/i18n.js`, except the macOS menu and alerts in `desktop/macos/` and the English startup and error messages of the Windows and Linux hosts.
- Rejected requests carry a stable `code`, which the interface translates. A failed scan has only an English message, shown as is.
- If the page process of the web component stops, the host loads the page again.

## Where to look first

| Change | Start with |
|---|---|
| A screen or its text | `web/views/`, `web/shared/i18n.js` |
| A new request | `treex/api/routes.py`, then `treex/storage/` |
| What a scan records | `treex/indexing/traversal.py`, `treex/indexing/schema.py` |
| System-specific file behavior | `treex/platforms/` |
| Window, menu or startup | the folder of that system in `desktop/` |
| macOS facts for application links | the helper modes in `desktop/macos/Treex.swift` (`--treex-package-facts`, `--treex-app-groups`, `--treex-volume-format`) |
| Archive contents | `desktop/distribution.py`, `desktop/verify.py` |
