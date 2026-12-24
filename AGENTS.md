# AGENTS.md
<!-- kit-version: 0.15.0 -->

> **ONBOARDING STATUS: DONE** (set to PENDING to redo)

This file defines HOW to work in this project: rules, where to read, where to write. Architecture, scope and tasks live elsewhere (see "Doc map").

<!-- kit:begin 2855786236 -->
Do not edit this block: a kit upgrade replaces it. The project part below it holds the project's own rules and overrides this block.

## Documentation and hygiene rules
- Read and edit docs by the doc map. If no "Update when" matches the change, edit no doc.
- Record only what is not visible from code and `git log` and will help later, never "what was done". Link to existing text instead of copying it.
- Docs describe the project, not the conversation behind it: leave out the user, the agent and what they agreed.
- Follow `docs/guide.md` to record a decision, work with a spec or propose a new doc. A new doc file needs approval.
- Default size limits: `AGENTS.md` and `docs/notes.md` 150 lines each, one entry 3 lines; `.githooks/kit.conf` may change the file limits. When something does not fit, follow the Overflow rule in `docs/guide.md`; never silently cut it.
- If a doc contradicts the code, report it. Do not silently fix either one.
- Never commit progress reports, scratch files or the plan of the current task. Temporary files go to `.tmp/agents/`, which is git-ignored.

## Change discipline
- Keep each change to its task. Leave unrelated refactoring, renaming, reformatting and restructuring out of it.
- Before adding code to fix a suspected problem, show that it fails without the change.
- Do not mix unrelated changes in one commit.
- If the repository has a pull request template (usually `.github/pull_request_template.md`), write pull request descriptions by it. Command-line tools often do not fill it in on their own.

## Safeguards
- Never write secrets (keys, tokens, passwords, private URLs, personal data) into any file or commit; use environment variables. If the repo is public, keep internal names and details out of it too.
- Do not force-push or otherwise rewrite shared Git history without approval.
- Do not bypass a git hook (`--no-verify`, `KIT_SKIP=1`) without approval.

## Engineering defaults
- Add abstractions only for a concrete need.
- Code comments: minimal, explain "why", not "what".
- Derive expected test results from the requirements, not from the implementation. Never weaken a test just to make it pass.
<!-- kit:end -->

## Project
Treex is a local disk explorer for macOS, Windows and Linux. Python 3.11+ (stdlib), SQLite, vanilla JS, Swift (macOS), Go (Windows launcher), GTK/WebKitGTK (Linux).

## Commands
- Run: `.venv/bin/python scripts/dev.py run` (Windows: `py -3 scripts/dev.py run`). Build the macOS app first or extract the Windows or Linux ZIP into `dist/` with its `Treex/` folder.
- Build: `python3 scripts/dev.py build macos`, `windows` or `linux`. On a Mac, `build all` makes the five release archives (see README for prerequisites).
- Test: `.venv/bin/python -m unittest discover -v` and `node --test tests/*.test.mjs`.
- Browser: Node 22+, Playwright and Chromium per README. Run `NODE_PATH="$PWD/build/browser-tests/node_modules" TREEX_PYTHON="$PWD/.venv/bin/python" node --test tests/browser.cjs`.
- Format check: `gofmt -l desktop/windows` must print nothing. None for Python and JavaScript.
- Lint: `go vet desktop/windows/launcher.go desktop/windows/launcher_test.go`. None for Python and JavaScript.

## Project rules
Rules for everyone who works on this project. They override the kit block above.
- Language of code, comments, documentation and commits: English. Russian belongs only in the interface translation and the tests that check it.
- Commit messages: Conventional Commits.
- Repo visibility: public.
- Commit guard: block above 1000 changed lines or 30 files.
- Verification before handoff: run relevant tests and configured lint, review the diff and untracked files.
- New dependencies: require approval.
- Protected areas, changed only with approval: `.github/workflows/`; packaging and release checks in `desktop/` (`build.py`, `toolchain.py`, `distribution.py`, `verify.py`, `requirements-build.txt`, `build_*.py`, `macos/publish_macos.py`); the index schema (`treex/indexing/schema.py`) and the format of saved user data.
- Project knowledge: caveats, agreements and small deferred work go to `docs/notes.md`, decisions to `docs/decisions.md`, larger deferred tasks to `docs/specs/`.
- README: keep focused on description, setup and usage. Update when setup or run steps change.
- Project-specific notes: inspect user data read-only. Start measurements only on explicit request.
  Show evidence and limitations. Leave conclusions and actions to the user.
  Preserve existing SQLite indexes, saved user state and the desktop builds for all three systems.

## Doc map
Always read at session start: this file and `docs/notes.md`. Everything else only when its "Read when" applies.

| File | Read when | Update when |
|---|---|---|
| `AGENTS.md` | every session | only with approval |
| `docs/notes.md` | every session | a caveat, an agreement or small deferred work appears |
| `docs/decisions.md` | changing behavior or architecture, proposing an alternative | a decision is made or replaced |
| `docs/specs/` | starting a task that may have a spec there | a task is deferred, worked on or closed |
| `docs/guide.md` | recording a decision; working with a spec; creating, splitting or restructuring a doc; a size limit is reached | never |
| `docs/project.md` | starting work in an unfamiliar area; a request touches scope, priorities or product principles | goals, principles, scope or terminology change |
| `docs/architecture.md` | changing structure, scanning, storage or platform integration; unsure where something belongs | a component, boundary, data flow or key technical choice changes |
| `docs/usage.md` | changing user-facing behavior; answering how a feature or figure works | a screen, control, limit or figure changes its behavior |
<!-- topic docs are added here as new rows, only through the process in docs/guide.md -->

If the needed information is not in these files, read the code and `git log`. Do not guess.
