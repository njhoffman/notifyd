# CLAUDE.md

Guidance for Claude Code in this repository. `README.md` is the overview, `docs/config.md` the
reference, `docs/design.md` the architecture, `docs/research.md` what other daemons do.

## Commands

- `just test [pytest args]`: the whole suite, through test-progress when it is installed. In parallel
  once `just test-setup` has made `.venv` (pytest-xdist). One file or test:
  `.venv/bin/python -m pytest -q tests/test_rules.py -k name`.
- `just lint`: ruff over src, tests, tools and bin.
- `just docs`: writes the man pages and README's command list from the parsers. Run it after any change
  to a command, a switch or the version; the tests fail when they are stale.
- `just demo`, `just preview`: a tour and the presets, on private daemons shown on the real display.
- `just compliance`: protocol checks against notifyd, dunst and deadd.
- `tools/with-daemon.sh CONFIG -- COMMAND`: COMMAND against a private daemon (own bus, state and cache).
  Put `xvfb-run -a` before it to keep it off the screen.

## Layout

`src/notifyd/`:

- `server.py`: D-Bus, the spec's interface and notifyd's own (`io.github.njhoffman.Notifyd`, for `ctl`).
- `manager.py`: every notification's state: ids, replacing, queues, timers, closing, actions, history.
  Its mixins: `state.py` (state.json, open.json), `timed.py` (pause, modes, schedule, inhibit),
  `parked.py` (snoozed and hidden ones, and those left open after their time).
- `rules.py`: matching, rewrites, `resolve()` (a notification's settings). `config.py`: `DEFAULTS`,
  validation, presets. `model.py`: `Notification` and the hint names.
- `sliders.py`, `mpris.py`, `volume.py`, `brightness.py`: what the center's rows read and set.
- `render/gtk.py`: the popups. `render/center.py`: the notification center. `render/css.py`: style to CSS.
- `effects.py`: `run:` commands, filters, sounds, idle time. `markup.py`: Pango markup.
- `cli.py`, `send.py`: the two commands. `helptext.py`, `manpage.py`, `completion.py`, `topics.py` make
  help, man pages and completions from the same parsers.
- `daemon.py`: startup, reload, `--replace`, the screen lock.

## Invariants

- `manager.py`, `rules.py`, `config.py` and `model.py` use neither GTK nor D-Bus. The manager gets its
  renderer, scheduler and runners passed in, and is tested with `tests/fakes.py`.
- One main loop does everything, so nothing in the daemon may block it: D-Bus calls to other programs
  are async, commands run in threads or as `Gio.Subprocess`. (`sender_info` asks the bus itself, with a
  500 ms limit.)
- A bad notification, rule, style, file or renderer error is logged and never stops the daemon or loses
  a notification. Everything a sender sends is untrusted: sizes, colors (`css_color`), links, image data.
- Files with notification text are private (0600, through `files.py`).
- A new config key goes in `DEFAULTS`, `docs/config.md` and the check; `SETTING_KEYS` in `rules.py`
  decides whether a rule may set it.
- `notifyd-send` has to start fast and work with any daemon: it imports config code only when needed.
- Help follows help-format v1; every command, switch and value has a summary and a page (tested).

## Tests and measuring

- Tests never touch the real session: they start their own D-Bus and Xvfb, and `tests/conftest.py`
  isolates state and cache. Do the same in one-off scripts; do not experiment on the running daemon.
- `~/.local/bin/notifyd` links to this checkout, so the live daemon runs the new code at its next
  restart. `ctl` says when it is older than the code.
- Performance: compare the daemon's CPU time (`/proc/PID/stat`) and RSS over many notifications. An idle
  daemon and a still popup use no CPU.

## Versioning

The version is in `VERSION` and in `__version__` (`src/notifyd/__init__.py`, what the code and the
package read); a test keeps them equal. A release: change both, `just docs`, move `[Unreleased]` in
`CHANGELOG.md` to the version, commit as `notifyd X.Y.Z: summary`, tag `vX.Y.Z` (annotated). Open work
is in `TODO.md`, finished items older than two weeks in `TODO.done.md`.
