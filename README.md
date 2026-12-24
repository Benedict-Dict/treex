# Treex

Treex is a local disk explorer for macOS, Windows and Linux. It shows what takes up space, how folders are structured, what changed between scans and, on macOS, which files are linked to an application. Metadata is stored in a local SQLite index.

Treex opens its own window and works offline. It has no local web server and does not need a separate browser.

![Folder tree with sizes and the details of the selected folder](docs/images/tree.png)

<details>
<summary>More screenshots: overview and changes</summary>

![Overview with free space and the largest folders](docs/images/overview.png)

![Folders that grew or shrank between two scans](docs/images/changes.png)

</details>

The screenshots show Windows 11. The interface on macOS and Linux is the same, except that macOS also has the **Applications** section.

1. **Your files are only read.** Treex writes its own indexes, settings, saved lists and snapshots.
2. **Scans are explicit.** A scan starts when you ask for it. Nothing is monitored in between.
3. **Facts come with evidence.** You see sources, check times, match reasons and gaps in the data.
4. **You make the decisions.** Treex does not recommend deletions or generate commands.

More: [using Treex](docs/usage.md), [project overview](docs/project.md), [architecture](docs/architecture.md).

## Download and verify

The source code is open. Download an archive from the [latest release](https://github.com/Benedict-Dict/treex/releases/latest) or [build Treex yourself](#build-from-source).

| System | Archive | Requirements |
|---|---|---|
| macOS, Apple silicon | `Treex-macOS-arm64.zip` | macOS 13 or later |
| macOS, Intel | `Treex-macOS-x86_64.zip` | macOS 13 or later |
| Windows 10 and 11 | `Treex-Windows-x64.zip` | WebView2 Runtime. Runs on Windows 11 ARM64 through built-in emulation |
| Linux, Intel and AMD | `Treex-Linux-x64.zip` | glibc 2.35 or later, GTK 3 and WebKitGTK 4.1 |
| Linux, ARM64 | `Treex-Linux-arm64.zip` | glibc 2.35 or later, GTK 3 and WebKitGTK 4.1 |

Each archive has a checksum file with the same name, for example `Treex-macOS-arm64.sha256.txt`. Download both into one folder and run the command for your system there. `OK` means the archive was downloaded without changes or damage.

```sh
shasum -a 256 -c Treex-macOS-arm64.sha256.txt   # macOS
sha256sum -c Treex-Linux-x64.sha256.txt         # Linux
```

On Windows compare the two values yourself:

```powershell
Get-FileHash Treex-Windows-x64.zip -Algorithm SHA256
Get-Content Treex-Windows-x64.sha256.txt
```

### First launch warning

The builds are not signed with paid Apple or Microsoft certificates, so the system cannot identify the publisher and shows a warning. The warning alone does not mean that anything harmful was found. Verify the checksum first.

- **macOS.** Try to open `Treex.app` and close the warning. Then open System Settings → Privacy & Security, find the message about Treex and click **Open Anyway**. [Apple instructions](https://support.apple.com/guide/mac-help/mh40616/mac).
- **Windows.** In the SmartScreen window click **More info**, then **Run anyway**. If Smart App Control is on, Windows 11 can block an unsigned application without offering that button. [Microsoft documentation](https://learn.microsoft.com/windows/apps/package-and-deploy/smartscreen-reputation).
- **Linux.** There is no comparable system-wide signature check.

## Run

Unpack the archive into a writable folder and keep `Treex Data` next to the program: it holds the index and settings. Click **Start scan** for the first scan. Later launches open the finished index immediately. The interface is in English by default. Russian is available in **Settings**.

### macOS

Open `Treex.app` in Finder. The first scan covers the internal disk from `/`. If `Treex Data` is missing or not writable, data is stored in `~/Library/Application Support/Treex`. To scan a different root, close Treex and run:

```sh
open Treex.app --args --root "$HOME/Documents"
```

### Windows

Run `Treex.exe`. The first scan covers the local volumes under Computer. The window has no option for another root. The [Microsoft Edge WebView2 Evergreen Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) is required. If it is missing, Treex offers to open the Microsoft page. For a computer without a network connection, download the standalone x64 installer in advance.

### Linux

Run `./Treex`. The first scan covers your home folder. To choose another root, run `./Treex --root "$HOME/Documents"`. Keep the `_internal` folder next to it. The window needs the system `/usr/bin/python3` 3.8 or later, PyGObject, GTK 3 and WebKitGTK with API 4.1. On Debian and Ubuntu:

```sh
sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1
```

If the window does not open, start `./Treex` from a terminal to see the error.

## Build from source

Install the tools for your system once, download the source code and run one command in the project folder. The script downloads everything else into `build/` and does not change PATH or system packages. The finished archive appears in `dist/`.

### macOS

1. Install the Apple command line tools with `xcode-select --install`.
2. Install Python 3.11 or later, for example from [python.org](https://www.python.org/downloads/) or with `brew install python`. The Python included with the Apple tools can be too old.
3. Build and open the app:

```sh
python3 scripts/dev.py build macos
open dist/Treex.app
```

The app is built for the processor of your Mac. The oldest macOS it supports depends on your Python and is printed at the end.

### Windows

1. Install [Python 3.11 or later](https://www.python.org/downloads/windows/) and [Go 1.26 or later](https://go.dev/dl/), then open a new terminal.
2. Build the x64 version:

```powershell
py -3 scripts/dev.py build windows
```

Extract `dist\Treex-Windows-x64.zip` and open `Treex.exe`.

### Linux

1. On Debian 12, Ubuntu 24.04 or later, install the build packages:

```sh
sudo apt install python3 python3-venv python3-dev binutils
```

2. Build the version for your processor:

```sh
python3 scripts/dev.py build linux
```

Extract the ZIP from `dist/` and start Treex as described in [Run → Linux](#linux). The window also needs the GTK packages listed there. The archive works on systems with the same or a newer glibc.

### All release archives on one Mac

This is for maintainers. It needs a Mac with Apple silicon, Rosetta, Go and a running Docker, in addition to the macOS tools above.

| Command | Result in `dist/` |
|---|---|
| `python3 scripts/dev.py build all` | All five archives with checksum files |
| `python3 scripts/dev.py build macos --release` | macOS ARM64. Add `--arch x64` for Intel |
| `python3 scripts/dev.py build windows` | Windows x64 |
| `python3 scripts/dev.py build linux --arch x64` | Linux x64. Use `--arch arm64` for ARM64 |

`--release` uses a pinned Python so that the app supports macOS 13. Linux archives are built in a pinned Debian 12 container. Downloads are verified by checksum, and all of `build/macos`, `build/windows` and `build/linux` can be deleted and downloaded again. Each archive is checked against the source files before it replaces the previous one, see `verify` below.

## Development

The scanner uses only the standard library. Create an environment with `python3 -m venv .venv`, then run `.venv/bin/python scripts/dev.py --help` from the project root. On Windows use `.venv\Scripts\python.exe`.

| Arguments after `scripts/dev.py` | Action |
|---|---|
| `run` | Open the local build from `dist/`. On Windows and Linux, first unpack the ZIP into `dist/` with its `Treex/` folder |
| `backend --data-dir FOLDER` | Run only the backend. It reads one JSON request per stdin line, replies on stdout and exits when stdin closes. `--root FOLDER` sets the scan root |
| `scan --root PATH --db INDEX` | Scan from the command line. See [scan options](docs/usage.md#scanning-from-the-command-line) |
| `test` | Run the Python and JavaScript tests. Use `test python` or `test js` for one suite |
| `test go` | Run the portable launcher tests. Requires Go |
| `test windows` | Run the Windows x64 launcher tests, including lock inheritance. Other systems only compile them |
| `test browser` | Run the interface scenarios in Chromium |
| `test visual` | Compare the interface with reference screenshots. `--update` replaces them after an agreed change |
| `check` | Check the documentation and run `test`. Requires Bash, Git and Node.js |
| `check --full` | Add the browser, visual and launcher tests and verify the archives in `dist/`. Use `--dist FOLDER` for another folder |
| `verify macos`, `verify windows`, `verify linux` | Check a finished archive against the current source files without running it. Use `--archive PATH` if there are several |

`PASS` means success, `FAIL` returns a non-zero exit code, and `SKIP` states the reason. `verify` compares the interface files in every archive and the Python sources in the Windows archive byte by byte. The macOS and Linux archives hold compiled Python, so there it compares the source checksums that the build recorded inside the archive. It does not prove that the compiled programs match the sources.

`check --full` does not build or launch the application. On macOS, `verify macos` also needs `Treex.app` next to the archive or in a folder named after the architecture.

JavaScript tests need Node.js 22 or later. Browser and visual tests also need Playwright and Chromium, which are not part of the Treex builds:

```sh
npm install --prefix build/browser-tests --no-save playwright@1.62.1
build/browser-tests/node_modules/.bin/playwright install chromium
```

Set `TREEX_CHROMIUM` to use an installed Chromium for the browser tests. The tests work with temporary folders and synthetic indexes and do not open a network port.

Visual tests compare the interface with reference screenshots of a synthetic index. The screenshots depend on local fonts, so they stay in `tests/visual/baseline/` and are not part of the repository. Create them with `test visual --update` before changing the interface. `check --full` compares them only on macOS arm64. Differences are saved in `build/visual-results/`.

## Contributing

Bug reports and ideas are welcome as GitHub issues, and fixes as pull requests. In a report, include your system, the Treex version from **Settings** and the steps that lead to the problem. Remove private paths from screenshots and logs. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

For larger changes, open an issue first. After cloning, run `git config core.hooksPath .githooks` once to enable the commit checks. Before a pull request, run `python scripts/dev.py check`. You keep the copyright to your contribution and publish it under the license of the project.

## License

Copyright (C) 2026 [Benedict-Dict](https://github.com/Benedict-Dict). Treex is open source under the [Apache License 2.0](LICENSE). You may use, change, share and sell it, also as part of closed software. If you distribute Treex or a modified version, include the license, mark the files you changed and keep the author attribution from [NOTICE](NOTICE).

`NOTICE` also lists the third-party components inside the finished archives and their licenses. Both files are included in every archive.
