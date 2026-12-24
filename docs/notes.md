# Notes

What to know in every session. Rules: "Documentation and hygiene rules" in `AGENTS.md` and `docs/guide.md`.
Limit ~150 lines; one entry <= 3 lines. Record only what is not visible from code and `git log`.

## Deferred
<!-- - what to do -> when to come back to it (link to the spec if there is one) -->

## Caveats
- Keep PyInstaller library paths out of the Linux window process, or GTK and WebKit load the wrong libraries.
- The minimum macOS version follows the Python used for the build. Homebrew and pyenv Pythons give 26.x, so releases use `build macos --release` with a pinned python-build-standalone in `build/macos`, outside PATH.
- go-webview2 v1.0.23 drops the body passed to `CreateWebResourceResponse`, which leaves a blank page. Attach it with `PutByteContent`. Cross-compiling and `verify` do not catch this; only a real Windows launch does.
- The scanner keeps two open descriptors per folder level, so it raises the soft limit to 10240 itself. macOS starts apps with 256, while a terminal can allow far more and hide the problem.
- After pushing a `vX.Y.Z` tag, open the draft release archives on real systems before publishing. CI does not open the windows. If the release job runs again, delete the old draft first.

## Agreements
- Keep Linux alongside macOS and Windows under `treex/platforms/`. Reuse POSIX operations and isolate Linux-specific behavior when needed.
- Verify real launches on macOS, Linux and Windows, for ARM64 and x64 each. There is no native Windows ARM64 build, so check the x64 build there through emulation.
- README screenshots in `docs/images/` show the released Windows build after a real scan of made-up files, never of a personal disk. Retake them when the interface changes visibly.
