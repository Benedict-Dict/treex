# Decisions

- Purpose: what was chosen in this project, why, and what was rejected.
- Read when: changing behavior or architecture, or proposing an alternative to how something works.
- Update when: a decision is made, replaced or moved to a topic doc.
- Size limit: 150 lines
- Related: [notes.md](notes.md), [project.md](project.md), [architecture.md](architecture.md)

## Interface
- [2026-12-23] English is the fixed default language, with Russian as an option in Settings. Rejected: detecting the system language.

## Application links
- [2026-12-24] Links to an application state their evidence and have no confidence level. Rejected: guessing the source of every folder during a scan, because certain, probable and guessed matches looked like facts.

## Tests
- [2026-12-23] Reference screenshots and results of visual tests stay local and out of Git, because they depend on the fonts of one macOS version.

## Releases
- [2026-12-24] 0.1.0 ships unsigned, with a checksum file per archive and an explanation in the README. Rejected: a paid Apple or Microsoft certificate, because a recurring fee is not justified for a free open source project.
- [2026-12-24] CI and both macOS release archives run on GitHub's Intel Macs, because Apple silicon runners were often unavailable. The Apple silicon app is therefore first launched when the draft release is checked. Rejected: building macOS archives by hand on one computer, because users would have to trust that computer.

## License
- [2026-12-24] Apache-2.0, with author attribution in `NOTICE`. Commercial use and closed derivatives are acceptable; the license grants no rights to the name. Rejected: GPL-3.0-or-later, because the Windows archive includes Microsoft runtime DLLs and would need an additional permission.
