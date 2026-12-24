# Using Treex

- Purpose: How each Treex screen works, what its figures mean and where data is incomplete.
- Read when: changing user-facing behavior, or answering how a feature or figure works.
- Update when: a screen, control, limit or figure changes its behavior.
- Size limit: 200 lines
- Related: [README](../README.md), [project.md](project.md), [architecture.md](architecture.md)

## Scanning

**Start scan** builds the first index. **Scan again** replaces it with a new full scan. The current index stays usable during a scan, and afterwards Treex reopens the same folder or its nearest surviving parent.

**Cancel** is available during a full scan, a folder retry and a snapshot. Treex finishes the current read and discards the incomplete result. The previous index and snapshots are kept. Cancelling is no longer possible once the finished result is being saved. Closing the window stops a running scan and keeps the last finished index. If a scan was killed, the next one removes its working files.

Treex does not replace an index made by a newer version of Treex.

If access to a folder was denied, open it in the tree or from **Errors** and click **Retry scan**. Treex walks that folder again and updates the totals of its parents. Indexes of versions 1–3 need a full scan first.

### Incomplete data

- **partial** next to a folder size means that errors or skipped items were recorded inside it. The size and file count cover the measured part. Tree filters do not change this mark.
- **Size unknown** means that the item itself could not be measured.
- Configured exclusions define the scan boundary and are not counted as errors.

### Sizes

- Size on disk is the allocated space without directory blocks. Within each subtree, hard links to one file are counted once, so sibling folders can add up to more than their parent.
- Logical size is the sum of the lengths of all files and links, without the folders themselves.
- **GB / GiB** in Settings changes only how sizes are displayed. Details show exact values in bytes.
- On macOS, compare size on disk with `du -xsk`. `du -A -l -xsk` is close to the logical size but a little larger, because it also counts folders.
- System storage figures also include data outside the accessible tree. Treat them as a reference point.

## Overview

The overview shows free space at the last measurement, the indexed size and up to 12 of the largest folders directly under the scan root or volume roots. If there are more, the screen and the summary say so. Bars are relative to the largest folder in the list.

After a scan of a whole disk (`/`, or all drives on Windows) the overview also shows **Used on disk**, as the system reported it at the end of the scan, and **Not in the index**, the difference from the indexed size. The note lists possible reasons, such as denied access, and does not split the difference between them. macOS service volumes share the disk with the Data volume, so their space is always part of it. If the index is larger, for example because copied files share data on APFS, the note says by how much. Both figures are absent for a single folder, for an index that includes other volumes and for indexes made by earlier builds. Retrying a folder updates the indexed size but keeps the used space of the full scan.

Opening the overview or switching sections never starts a check.

## Tree

- Click a folder to make it the root of the tree. **Back** returns to the previous view, and the path at the top leads to any parent. Treex remembers expanded rows, selection and manual zoom for the last 16 steps while the index and tree settings stay the same.
- The "more" card shows the number and total size of the remaining items under the current filters. Click it to load the next group. A file already shown after a search is not counted again.
- Scroll to zoom at the pointer, Shift-scroll to move sideways, drag to pan. On macOS, two fingers move the tree and pinching zooms.
- In a small window Treex collapses distant levels but keeps the chosen depth and the selected file. Fitting the tree to the window shows all loaded levels.
- Hovering over or focusing a node shows its details. Clicking a file keeps them open. Right-click or use the "…" menu for actions on an item.
- **Filters** show hidden files, limit the tree to folders, hide errors and set a minimum size. **View** sets the depth and the number of branches. **Color** marks nodes by type, size or age.
- **Errors in tree** shows failed nodes in red, ahead of other children.

## Search

Search temporarily replaces the details panel. Limit it by folder, type, minimum size and modification date. The selected folder stays the search scope while you navigate and is always visible. **Entire index** removes the limit and **Current folder** selects the open branch. **Reset filters** keeps the query. Accented letters match whether the disk stores them as one character or as a letter with a mark. Results open in the tree, copy a path or, on macOS and Windows, show the file in Finder or Explorer. Largest and oldest modified files and packages are listed under Collections.

Contents of a macOS package can be searched only if they were indexed, see `--follow-bundles` below.

## Changes

### Full scans

After two comparable full scans, **Changes** lists folders and files that were added, removed, grew, shrank or changed their metadata. Moves are recognized only for files and need a creation time, which Linux does not report: there a moved file appears as removed and added, as a renamed folder does on every system. Click a folder to limit the file list to it. Switch between size on disk and logical size. Changes in access to folders and volumes are shown separately.

Treex keeps the last report with changes. If a new scan finds none, that result is shown with its dates, and **Show last report with changes** opens the earlier report. The baseline is always the last full scan. Retrying one folder does not change it. A different root or scan options create a new baseline. File contents are never read for the comparison.

### Folder snapshots

1. Choose **Take snapshot** in the "…" menu of a folder. The name is optional.
2. Open **Changes → Folder snapshots**, select the folder and click **Measure again** whenever you want. Treex can be closed in between.
3. Compare two snapshots of the same folder on the same device with the same exclusions.

A snapshot walks the folder within its volume, including package contents, and does not change the main index. The space it takes grows with the number of entries. If the walk was incomplete, Treex shows the number of gaps and hides the total difference. Saved snapshots can be viewed and compared even when the main index is missing. A new measurement needs an index that contains the folder. Single snapshots cannot be deleted.

### Free space

**First measurement** and **Measure again** record free space on the volumes and show both values with the difference. **New pair…** replaces the readings after confirmation.

A comparison shows how metadata differed between two moments. It does not establish the cause.

## Project data and Saved

**Project data** lists indexed dependencies, virtual environments, build outputs and caches. Categories follow the folder structure and marker files such as `pyvenv.cfg` and `Cargo.toml`.

**Save** stores a path with its metadata from the index. In **Saved**, each size shows its source. **Check paths** queries availability and metadata for all saved items once. For a file it includes the size on disk. For a folder it does not cover the contents: take a snapshot for that.

## Summaries

**Copy summary** is available in Overview, Changes, Project data and Saved. **Branch summary** copies the visible part of the current folder. Lists copy the loaded rows and say whether more exist. Summaries contain data without instructions or recommendations and can include full paths, so check them for personal information before sharing. Treex does not send anything.

## Application links (macOS)

**Applications** groups packages by Bundle ID and shows the number of packages, and the version and size of the largest one. Names and versions come from Info.plist at scan time. **Check package metadata** reads Info.plist again for indexed paths and keeps the result in memory until the index changes or Treex closes. It also speeds up link checks with older indexes.

**Check links and running instances** opens the **App connections** window and runs one check of standard folders, package metadata, shared containers, installer receipts and background component descriptions, and asks macOS for running instances of the selected Bundle ID. Paging and copying use the same result. Every item shows the reason for the link and its indexed size. **Show in Finder** also works outside the index.

- Matching uses the Bundle ID, display and internal names and the package name. It respects word boundaries, capital letters and digits: `PDFExpert` matches `PDF Expert`, while `Fusion` does not match `Diffusion`. Three-character names match only as whole words.
- A vendor name from the Bundle ID is only an additional sign. Neither a name nor a vendor match proves that a file belongs to the application.
- Incoming links cover indexed symbolic links, programs in accessible launchd files and embedded LoginItems. RunAtLoad describes a setting. Treex does not check whether services are registered or active.
- The last opened date comes from Spotlight, can be missing and does not prove a launch. A package creation date can differ from the installation date.
- **Sources and limitations** lists the check time and the numbers of read and skipped records. Zero means that no matches were found in the checked sources.

**Large folder breakdown** covers up to eight folders from 100 MiB, three levels deep, with up to five of the largest subfolders per branch. Files are grouped by their last extension at every indexed level: up to six groups in the short summary, up to 40 in the window and full report. Hard links can appear in several groups but count once in the folder size.

**Matches by folder** groups 12 or more name matches in one folder. Build and dependency folders such as `node_modules`, `target` and `.venv` include nested paths. **Copy summary** describes such groups by count, reasons and common extensions. **Copy full report** lists every path.

Application links are not available on Windows and Linux.

## Keyboard

| Action | macOS | Windows and Linux |
|---|---|---|
| Settings, search | ⌘, and ⌘F | Ctrl+, and Ctrl+F |
| Cancel the current scan | ⌘. | Ctrl+. |
| Previous view, parent folder | ⌘[ and ⌘↑ | Alt+← and Alt+↑ |
| Details | ⌘I | Ctrl+I |
| Sidebar | ⌥⌘S | |
| Zoom in, zoom out, fit tree | ⌘=, ⌘−, ⌘0 | +, −, 0 |
| Overview, Tree, Applications, Changes, Saved, Project data | ⌘1–⌘6 | |
| Copy the current summary | ⇧⌘C | |

`/` also opens search, and Esc closes the panel.

## Windows notes

- Hidden files are recognized by the `Hidden` attribute and a leading dot. POSIX `UID`, `GID` and mode are shown as `—`.
- Junctions and other reparse points, including cloud storage placeholders, are marked and skipped. Their contents are not opened.
- If another program keeps the index open and Windows blocks its replacement, Treex keeps the previous index. Close that program and scan again.

## Scanning from the command line

```sh
.venv/bin/python scripts/dev.py scan --root "$HOME/Documents" --db data/documents.sqlite --progress
```

Without options Treex scans the home folder into `data/index.sqlite`.

- `--progress` writes counters and the current folder to stderr as JSON lines.
- `--exclude PATH` skips a path with everything below it. Repeat it for more paths. Relative paths start at `--root`.
- `--follow-bundles` adds the contents of macOS packages such as `.app` to the index. Package sizes are counted without it too.
- `--cross-devices` allows crossing into other devices, including firmlinks that report another device.
- `--include-volumes` removes the `/Volumes` exclusion. Mounted disks also need `--cross-devices`.

To scan the whole internal macOS disk:

```sh
.venv/bin/python scripts/dev.py scan --root / --cross-devices --db data/full-disk.sqlite
```

The system Data volume is counted through visible paths such as `/Users`. `/System/Volumes/Data`, service volumes, `/dev`, `/private/var/vm` and everything in `/Volumes` are excluded by default. Volumes mounted elsewhere are included. If access is denied, the index is still saved with the errors marked. To give access to `Treex.app` or the terminal, open System Settings → Privacy & Security → Full Disk Access.

Read the index summary with the built-in SQLite:

```sh
.venv/bin/python -c 'import sqlite3; db = sqlite3.connect("file:data/index.sqlite?mode=ro", uri=True); print(*db.execute("SELECT key, value FROM meta ORDER BY key"), sep="\n")'
```
