# TODO

notifyd: one notification daemon for this desktop that combines deadd's look and notification
center with dunst's rules, stacking and CLI, plus preset styles, a notify-send replacement and
colorful logging. Research is in `docs/research.md`, the design in `docs/design.md`, the config
reference in `docs/config.md`. Every item has a priority, `(p1)` high, `(p2)` normal or `(p3)` low,
and a category: bug, feature, refactor, docs, test, chore or perf. Decisions taken on 2026-11-10
(Python + GTK3, YAML, Pango plus preset-named styles, rules override sender timeouts, notification
center after popups + history) are under Completed.

Reviewed: 2026-12-30

## Performance and resource limits

- [x] **A flood of notifications takes quadratic time, worst while paused.** (p2) [perf] (added 2026-12-30) (done 2026-12-30 02:02) Each held-back arrival rewrites state.json and open.json in full
      `manager.py:229-230` calls `_save_state()` per held-back notification; `state.py:176-191` serializes
      every held record and calls `_save_open()` synchronously, skipping its 100 ms debounce. Measured
      paused: 500 arrivals 1.0 s, 1000 4.6 s, 2000 17.5 s on the main loop; unpaused 2000 still 2.1 s,
      mostly `_replace_target` (`manager.py:323`: re-parses urgency per open notification, `hidden` is a
      list). `_flood_target` (`manager.py:360`) keeps every arrival within `per`. Fix: debounce
      `_save_state` like `_open_changed` (flush in `shutdown()`), keep only the last `count` arrival
      times, make `hidden` and `snoozed` sets; a timing test for 2000 arrivals while paused.
- [x] **Rule commands and filters can start any number of processes at once.** (p3) [perf] (added 2026-12-30) (done 2026-12-30 02:03) A flood matching a rule with `run:` or `filter:` starts one `sh` and up to two threads per notification
      `_admit` (`manager.py:209`) runs the receive hook for every arrival, even ones rate-limit folds into
      the flood card; `effects.Runner` and `Filter` start threads per command with no cap. Fix: skip the
      receive hook for `n.flood` notifications (or once per flood card) and cap concurrent commands
      (about 32), queueing or dropping the rest with one warning.
- [x] **The renderer's `missing_seen` set grows until the next reload.** (p3) [perf] (added 2026-12-30) (done 2026-12-30 02:05) One entry per distinct icon, image path or monitor name that failed to load
      `render/gtk.py:955` and `:1111` add every failed source; only `reload` clears it (`gtk.py:455`). A
      sender using a new temp path per notification grows it without bound. Fix: a small LRU (about
      256 entries), as `DESKTOP_ICONS_KEPT` does for `_desktop_icons`.

## Center and popup layout

- [x] **The center's search matches markup tags and entities.** (p3) [bug] (added 2026-12-30) (done 2026-12-30 02:06) `/` searches the raw Pango source; `ctl history --grep` searches the plain text
      `render/center.py:1072` `matches()` joins raw summary, body and app: `b` or `span` matches every
      card with markup, `a & b` misses `a &amp; b`. Clear during a search (`center.py:1265`) uses the
      same matcher, so it can forget cards never meant to match. Fix: match on `markup.plain_text()`
      (raw for `markup: plain`), cached per entry; a test_center case with a bold body.
- [x] **Text that flows under the image.** (p3) [feature] (added 2026-12-30) (done 2026-12-30 02:13) Body lines past the image's height use the full width, as powerd's memory card wants
      `render/gtk.py` `build_card` puts the picture and a vertical text box side by side in a horizontal
      box, so every line stays in the narrow column. GTK3 labels cannot float text around a widget.
      Options: (a) a rule setting (`image.wrap`) that lays `content` out as a Gtk.Grid, title, progress
      and as many whole body paragraphs as fit beside the image (measured with
      `get_preferred_height_for_width` at the column width), the rest below spanning both columns;
      (b) the same, but splitting a paragraph mid-way at the image's bottom edge through Pango line
      iteration and splitting its attribute list, true flow at more cost. Either has to keep the
      hover-to-expand body (`body_part`), `body.max-lines` and the `body_end` row working across two labels.

## notifyd-send

- [x] **`notifyd-send -i` should also send the image-path hint, as notify-send 0.8 does.** (p3) [bug] (added 2026-12-30) (done 2026-12-30 02:23) A script moved from notify-send to notifyd-send loses its picture
      notify-send 0.8.8 sends `-i ICON` as app_icon and as the image-path hint (powerd's dialog-warning
      shows as the card's picture that way). `notifyd-send -i` sets only app_icon (`send.py` --icon),
      which notifyd draws in the header, so a rule hiding app-icon leaves no icon at all. Send
      image-path too when `--image` is not given, as notify-send does; note it in the help.

## Importers

- [x] **`notifyd import dunst` writes configs that `notifyd check` rejects, and crashes on non-UTF-8 files.** (p3) [bug] (added 2026-12-30) (done 2026-12-30 02:14) Values are copied without checking; a bad file ends in a traceback
      `timeout = abc` under `[urgency_low]` imports with exit 0; `notifyd check` then fails ("expected a
      duration"): `_dunst_duration` (`importer.py:294-300`) returns non-numeric values unchanged. A
      non-UTF-8 deadd.yml or dunstrc raises UnicodeDecodeError: `import_command`'s `read()` catches
      only OSError, and its `css.read_text()` has no handler. Fix: run `load_config(text=...)` on the
      result before printing or writing (a `note:` and drop the key, or refuse with `-o`), catch
      UnicodeDecodeError as "not UTF-8 text" as `check` does; tests for both.

## History and restoring

- [ ] **A notification restored from the history loses its buttons, progress bar and layout hints.** (p3) [feature] (added 2026-12-30) `ctl pop` and the center bring back text, picture and tag only
      `Manager.entry_hints` (`manager.py`) knows urgency, category, stack tag, the ends and the picture; the
      `value` hint and the `x-notifyd-*` size, place and wrap hints are not in `summary_dict`, so a restored
      card can look different. Actions are dropped since the sender has already heard NotificationClosed.
      Fix: keep the plain layout hints and `value` in the entry; buttons only for rule commands (as now).
- [ ] **`ctl unhide` and `pop --persistent` of a hidden one show nothing while paused.** (p3) [bug] (added 2026-12-30) it goes to the held-back queue, though a popped one shows
      `ParkedMixin.unhide` calls `_hold_or_place`, whose `why_held` only lets critical ones and `n.again`
      through a pause. Asked for by hand, it should show as `pop` does (not over the lock).

- [x] **`ctl action --or-close` ($mod+grave) presses Stop on a running task's card.** (p1) [bug] (added 2026-12-30) (done 2026-12-30 13:41) a card whose only action is destructive counts as having a default one
      `Manager.default_target` (`manager.py`) takes a lone action as the default, and the claude-tasks cards
      send just `stop`, so the key meant to open or dismiss ends the task. Fix: with `--or-close`, only an
      action keyed `default` counts and any other card that stays is dismissed; or claude-tasks marks it.
      Done (0.76.1): that, and a card a click hides (the task cards) is hidden, not dismissed.

## Completed

### 1. Decisions (completed 2026-11-10)

- [x] **Language and toolkit.** (p1) [chore] (done 2026-11-10 17:19) Python + GTK3: GTK CSS for presets and live preview,
      native Pango, same stack as displayd. GTK4 cannot position windows on X11.
- [x] **Config format.** (p1) [chore] (done 2026-11-10 17:19) YAML.
- [x] **Agree on the config schema.** (p1) [docs] (done 2026-11-10 17:19) As in `docs/config.md`.
- [x] **Markup syntax for senders.** (p1) [chore] (done 2026-11-10 17:19) Pango plus preset-named styles
      (`<span class="accent">`).
- [x] **Timeout precedence.** (p2) [chore] (done 2026-11-10 17:19) A rule's timeout wins over the sender's.
- [x] **Notification center scope.** (p2) [chore] (done 2026-11-10 17:19) Popups + history first, the center later.

### 8. Project setup (completed 2026-11-10)

- [x] **Scaffold.** (p1) [chore] (done 2026-11-10 17:19) `src/notifyd`, `bin/notifyd`, pyproject (version in
      `notifyd/__init__.py`), ruff, Justfile (`test`, `lint`, `run`, `preview`, `install`,
      `import-deadd`), systemd unit.
- [x] **Tests.** (p1) [test] (done 2026-11-10 17:19) 118 pytest cases: config, rules, markup, manager (fake clock),
      importer, log, CSS, send parsing, and the daemon end to end on a private D-Bus, with the
      GTK renderer under Xvfb.

### 2. Core daemon (completed 2026-11-22)

- [x] **D-Bus server.** (p1) [feature] (done 2026-11-10 17:19) Own `org.freedesktop.Notifications`: `Notify`,
      `CloseNotification`, `GetCapabilities`, `GetServerInformation` (spec 1.2), signals
      `NotificationClosed` with correct reasons and `ActionInvoked`. Fail clearly when another
      daemon owns the name, naming it (as `notify-daemon owner` does).
- [x] **Replace semantics.** (p1) [feature] (done 2026-11-10 17:19) `replaces_id` updates in place and returns the same
      id (deadd returns a new id, so backdrop closes the old one with gdbus). Also replace by
      tag: `x-dunst-stack-tag`, `x-canonical-private-synchronous`, `synchronous`.
- [x] **Hints.** (p1) [feature] (done 2026-11-10 17:19) urgency, category, desktop-entry, `image-path` (path or file://
      URI), `image-data`, `icon_data`, `value` (progress bar), `resident`, `transient`.
- [x] **dunst color hints.** (p3) [feature] (done 2026-11-10 17:33) `fgcolor`/`bgcolor`/`frcolor`/`hlcolor` as style
      overrides that rules can still override (`rules.hint_style`).
- [x] **Sound hints.** (p3) [feature] (done 2026-11-10 17:39) `sound-file`/`sound-name`/`suppress-sound` (play with
      canberra-gtk-play or paplay), and a `sound:` rule key.
- [x] **Expiry.** (p2) [feature] (done 2026-11-10 17:19) Timeouts paused while hovered, resumed with what was left
      (at least 1 s); critical never expires by default (`timeout-critical`).
- [x] **Idle threshold.** (p3) [feature] (done 2026-11-10 17:39) dunst's `idle_threshold`: no expiry while the user is
      idle (XScreenSaver idle time via Xlib or `xprintidle`), so nothing is missed at lunch.
- [x] **History in memory.** (p2) [feature] (done 2026-11-10 17:19) The last `history.size` (100) with closed reason and
      matched rules; `notifyd ctl history`.
- [x] **History on disk.** (p3) [feature] (done 2026-11-10 17:33) `$XDG_STATE_HOME/notifyd/history.jsonl`, compacted at
      twice `history.size`; a torn last line is skipped.
- [x] **History pop.** (p3) [feature] (done 2026-11-10 17:39) Re-show a closed notification (dunst `history-pop`), from
      `ctl history`: `notifyd ctl pop [ID]`.
- [x] **History picker.** (p3) [feature] (done 2026-11-10 17:44) rofi or fzf over `ctl history --json`, popping the one
      chosen: `notifyd ctl history --pick` (fzf).
- [x] **Pause.** (p2) [feature] (done 2026-11-10 17:19) `ctl pause/resume/toggle`: everything but critical is held back
      and replayed on resume.
- [x] **Modes.** (p2) [feature] (done 2026-11-10 17:33) mako-style named modes (`dnd`, `quiet`, `presentation`) that
      rules can match on (`match: {mode: ...}`), set with `notifyd ctl mode`, shown in `status`.
- [x] **Remember the mode.** (p3) [feature] (done 2026-11-10 17:39) The mode resets to normal when the daemon restarts;
      kept in `$XDG_STATE_HOME/notifyd/state.json`.
- [x] **Mode in the status bar.** (p3) [feature] (done 2026-11-10 17:49) A polybar module showing the mode and paused
      state: `notifyd ctl bar --follow`; the module itself is in `~/.config/polybar/TODO.md`.
- [x] **Duplicates.** (p3) [feature] (done 2026-11-10 17:33) Identical notifications stack with a `×N` count
      (`stack-duplicates`).
- [x] **Group by app.** (p3) [feature] (done 2026-11-10 17:49) mako's `group-by`: one card per app with the latest on top
      and a count: `group-by: [app]` (rule-settable). Expanding a group on hover is not done.
- [x] **Monitor choice.** (p2) [feature] (done 2026-11-10 17:19) `position.follow: mouse` (deadd's follow-mouse) or a
      fixed `position.monitor`, within the monitor's work area.
- [x] **Re-place on monitor changes.** (p2) [bug] (done 2026-11-10 17:33) The stack is laid out when a notification
      opens or closes; after displayd changes the layout (xrandr) open ones stay where they were
      until then. Now `monitors-changed` lays them out again, and the stack keeps the monitor it
      opened on until it is empty.

### 3. Rules and interception (completed 2026-11-22)

- [x] **Rule engine.** (p1) [feature] (done 2026-11-10 17:19) Ordered rules; `match` on app, summary, body, icon,
      category, urgency, desktop-entry, stack tag and any hint; exact, list or `/regex/i`. A
      matching rule applies any config key, later rules overriding earlier ones.
- [x] **Rewrites.** (p2) [feature] (done 2026-11-10 17:19) summary/body/app templates with named groups, urgency,
      stack tag, icon (`icon.name`), image (`image.path`), `skip`, `history.keep`.
- [x] **Actions from rules.** (p3) [feature] (done 2026-11-10 17:39) Add buttons with commands to matching notifications
      (deadd `action-commands`, e.g. playerctl buttons on song notifications).
- [x] **Scripts.** (p3) [feature] (done 2026-11-10 17:39) `run:` on match with the notification as env vars and JSON on
      stdin (dunst `script`), never blocking the display.
- [x] **Rule tracing.** (p2) [feature] (done 2026-11-10 17:19) `notifyd rules --app X --summary Y ...` shows which rules
      match and the resulting settings and timeout; the log lists matched rules per event.

### 4. Rendering and presets (completed 2026-11-22)

- [x] **Popup window.** (p1) [feature] (done 2026-11-10 17:19) Override-redirect GTK3 window, RGBA visual, WM class
      `Notifyd`, title `notifyd` (picom's `! name~=''` excludes nameless windows from shadows),
      deadd's layout.
- [x] **Pango markup.** (p1) [feature] (done 2026-11-10 17:19) Full Pango in summary and body, per-rule
      `markup: full|strip|plain`, named styles (`<span class="accent">`), fallbacks for bare `&`
      and broken markup.
- [x] **deadd preset.** (p1) [feature] (done 2026-11-10 17:19) The default, from `~/.config/deadd/deadd.css`.
- [x] **More presets.** (p2) [feature] (done 2026-11-10 17:19) dunst, minimal, card, tokyonight, high-contrast, as data
      files; user presets in `~/.config/notifyd/presets/`.
- [x] **Live preview.** (p2) [feature] (done 2026-11-10 17:19) `ctl preview [PRESET]`, `ctl preset NAME`,
      `notifyd presets --pick` (fzf: moving previews, enter switches).
- [x] **Progress bars and actions.** (p2) [feature] (done 2026-11-10 17:19) `value` hint as a bar, action buttons,
      clicks per `click.left/middle/right`.
- [x] **Hot reload.** (p2) [feature] (done 2026-11-10 17:19) On file change, SIGHUP or `ctl reload`; a broken file keeps
      the old config and says why.
- [x] **Check translucency and shadow on the real desktop.** (p1) [test] (done 2026-11-22 04:21) Under Xvfb picom
      draws a black root, so the 0.8 opacity and the shadow were not seen. Run
      `notifyd daemon --replace` on i3 + picom and compare with deadd side by side.
- [x] **Slide/fade animations.** (p3) [feature] (done 2026-11-10 17:44) Fade in/out (window opacity steps on a GLib
      timer). picom fades windows in, but `no-fading-destroyed-argb` skips translucent windows on
      the way out, so notifyd fades out (`fade.out`, 150 ms) and leaves fading in to picom.
- [x] **Preset gallery.** (p3) [docs] (done 2026-11-10 17:49) Screenshots of each preset in `docs/presets.md`
      (`tools/gallery.sh`, Xvfb without a compositor, so translucency is not shown).

### 6. Logging (completed 2026-11-22)

- [x] **Colored event log.** (p1) [feature] (done 2026-11-10 17:19) One aligned line per event, colored by urgency and
      event; `NO_COLOR` and non-terminals plain.
- [x] **Structured output.** (p2) [feature] (done 2026-11-10 17:19) `--log-format json`, `notifyd ctl watch [--json]`.
- [x] **Log levels.** (p3) [feature] (done 2026-11-10 17:19) `-v/-q`, `log.level`.
- [x] **Log file.** (p3) [feature] (done 2026-11-10 17:33) `log.file`, plain lines (rotation is left to logrotate).

### 7. Integration with this desktop (completed 2026-11-22)

- [x] **deadd importer.** (p1) [feature] (done 2026-11-10 17:19) `notifyd import deadd [-o config]`; style values equal to
      the deadd preset are left out, unsupported keys are reported.
- [x] **dunst importer.** (p3) [feature] (done 2026-11-10 17:39) `notifyd import dunst`: urgency colors into a preset,
      `[rule]` sections into rules.
- [x] **Song and wallpaper timeouts.** (p1) [feature] (done 2026-11-10 17:19) `examples/config.yaml`: songs (musicman,
      MPD, Spotify) and backdrop at 12 s; deadd's Spotify 3 s rule dropped.
- [x] **Install on this desktop.** (p1) [chore] (done 2026-11-22 02:54) `just install`, `just import-deadd`, then add
      the songs/wallpaper rules from `examples/config.yaml`; link `share/systemd/notifyd.service`
      into `~/.config/systemd/user/`.
- [x] **notify-daemon entry.** (p2) [chore] (done 2026-11-22 03:15) Tracked in `~/.shell/TODO.md` section 4 (its repo).
      Add `notifyd` to `~/.shell/scripts/notify-daemon` (`ORDER`, `BIN`, `UNIT=notifyd.service`) so `notify-daemon use notifyd|deadd` switches. Its
      `owner()` reads `/proc/PID/exe` (python3 for notifyd) before `comm`; it needs to try `comm`
      too, and its `pkill -f` pattern must match `notifyd daemon`.
- [x] **picom rules.** (p2) [chore] (done 2026-11-10 17:19) Checked `~/.config/picom/picom.conf`: no rule targets class
      `Notifyd`, and the window has a name, so it gets the shadow like deadd.
- [x] **Notification center toggle.** (p3) [feature] (done 2026-11-10 17:44) `$mod+grave` sends SIGUSR1 to deadd
      (`~/.config/i3/conf.d/60-apps.conf:101`); move it to a `notifyd ctl center` once the
      center exists (section 10). Done: notifyd toggles its center on SIGUSR1 too, so the
      binding needs no change; `notifyd ctl center` also works.
- [x] **i3 center binding.** (p2) [chore] (done 2026-11-22 03:15) `$mod+grave` runs `kill -s USR1 $(pidof
      deadd-notification-center)` (`~/.config/i3/conf.d/60-apps.conf:101`); with notifyd it needs
      `notifyd ctl center` (or `pkill -USR1 -x notifyd`: `pidof` matches the executable, which is
      python3 for notifyd). Belongs to the i3 config when notifyd replaces deadd.
- [x] **Stale deadd config copy.** (p3) [chore] (done 2026-11-22 03:19) `~/.config/deadd.yml` is an older copy of
      `~/.config/deadd/deadd.yml` (no backdrop rule); the importer reads the latter, and the old
      file can go.

### 9. Project (completed 2026-11-22)

- [x] **Spec compliance check.** (p2) [test] (done 2026-11-10 17:44) A script sending every hint and action combination
      used by musicman, backdrop and displayd, compared across notifyd, deadd and dunst:
      `just compliance` (`tools/compare.sh`); results in `docs/research.md` section 6.
- [x] **Packaging.** (p3) [chore] (done 2026-11-10 17:49) Installs into a venv made with `--system-site-packages`
      (`pip install --no-build-isolation .` offline), presets included; README says so.

### 10. Notification center (completed 2026-11-26)

- [x] **Center sidebar.** (p2) [feature] (done 2026-11-10 17:44) deadd's sidebar: history as cards, clear all, the pause
      toggle, opened with `notifyd ctl center` (and SIGUSR1 for the current i3 binding).
- [x] **Center now playing.** (p3) [feature] (done 2026-11-10 17:49) MPRIS now playing with previous/play-pause/next
      (`notifyd/mpris.py`), refreshed on the players' PropertiesChanged.
- [x] **Center volume and mode picker.** (p3) [feature] (done 2026-11-22 04:30) swaync-style volume slider and mute for the
      default output (`notifyd/volume.py`, pactl), and a picker of the modes rules match on (0.7.0).
- [x] **Center keyboard use.** (p3) [feature] (done 2026-11-22 04:45) The center is an override-redirect popup without
      focus: grab the keyboard while it is open (as rofi does), release it on hide; retry the grab
      briefly when i3 still holds it. Keys: Esc/q close, j/k and arrows move between cards, Enter
      shows one again, d/Delete forgets or closes it, C clears, p do not disturb, m next mode,
      space/n/N play-pause/next/previous, +/- volume. Done in 0.8.0.
- [x] **Center remote cover art.** (p3) [feature] (done 2026-11-22 04:53) Spotify's `mpris:artUrl` is `https://i.scdn.co/...`,
      skipped now. Fetch http(s) art for the now-playing row only (not notification images, which
      keep the no-network rule) in a thread: 3 s timeout, 2 MB cap, cached under
      `~/.cache/notifyd/art/`; draw without it, then fill it in. `center.remote-art`.

### 11. Maintenance (completed 2026-11-25)

- [x] **Preset descriptions cut at `#`.** (p2) [bug] (done 2026-11-22 04:49) `description:` in `presets/deadd.yaml` and
      `presets/dunst.yaml` is unquoted, so YAML reads ` #acf text` and ` #000811, thin frame...` as
      comments: `notifyd presets` prints "...on" for dunst and "...shadow)," for deadd, and
      `docs/presets.md` carries the cut text. Quote them, and add a test that every preset's
      description matches its file's first line.
- [x] **Man page version is stale.** (p3) [docs] (done 2026-11-22 04:30) `share/man/man1/notifyd.1` says `notifyd 0.6.0`
      while `__version__` is 0.6.1; nothing keeps them together. Test that `.TH` names the current
      version (or stamp it in `just install`).
- [x] **README install section predates the switch.** (p3) [docs] (done 2026-11-22 04:49) It still says to restart deadd
      with `notify-daemon ensure` and to link the unit by hand; now `notify-daemon use notifyd`
      (shell 0.126.0) does the switch, and `notify-daemon use deadd` goes back.
- [x] **`just install` links the systemd unit.** (p3) [chore] (done 2026-11-22 04:49) It links the binary, man page and
      completions but not `share/systemd/notifyd.service`, which had to be linked by hand.
- [x] **History keeps the sender.** (p3) [feature] (done 2026-11-22 05:46) Entries have no sender pid, process name or
      `desktop-entry` hint, so two senders using one app name (the Spotify client and musicman, both
      "Spotify") could not be told apart from `ctl history --json`. Record them on receipt and show
      them in `--json` and `ctl watch`.
- [x] **Rules match on the sender.** (p3) [feature] (done 2026-11-22 05:49) `match: {process: musicman}` (and `parent`,
      `desktop-entry`) on the sender recorded since 0.10.0, so a rule can drop one of two senders
      that share an app name (the Spotify client and musicman both send "Spotify").
- [x] **Center has no tests of its own.** (p3) [test] (done 2026-11-22 04:30) `render/center.py` is only exercised through
      the daemon tests; the widget work (section 10) adds `tests/test_center.py` for its rows.
- [x] **The unit claims the bus name.** (p2) [bug] (done 2026-11-25 22:12) `share/systemd/notifyd.service` had
      `Type=dbus` and `BusName=org.freedesktop.Notifications`, like dunst's unit; systemd refuses
      the second unit it loads that names the same bus, so after a daemon-reload notifyd's unit
      could not start (seen 2026-11-25 on charon). Done 2026-11-25 (0.11.1): `Type=simple`, no
      `BusName=`; `tests/test_unit.py`.

### 5. Sender and control CLI (completed 2026-11-27)

- [x] **notifyd send.** (p1) [feature] (done 2026-11-10 17:19) notify-send flags plus `--replace-name`
      (`--replaces-process`), `--tag`, `--image`, `--progress`, `--close`; waits and prints the
      chosen action.
- [x] **notifyd ctl.** (p2) [feature] (done 2026-11-10 17:19) status, history, close, action, close-all, pause, resume,
      toggle, reload, preset, preview, watch; over the `io.github.njhoffman.Notifyd` interface.
- [x] **Shell completion.** (p3) [feature] (done 2026-11-10 17:24) `notifyd completion zsh|bash|fish`, generated from
      the argparse tree; preset names complete live.
- [x] **Complete notification ids.** (p3) [feature] (done 2026-11-10 17:33) `ctl close`/`ctl action` ids could complete
      from the daemon: `ctl list --ids`, with the summary as the description in zsh and fish.
- [x] **Run the fish completion.** (p3) [test] (done 2026-11-27 22:06) fish is not installed here, so the fish script is
      only checked for its shape (`tests/test_cli.py`); `fish --no-execute` and `complete -C`
      tests skip. Check it on a machine with fish. Done 2026-11-27 with fish 4.2.1: the
      completion tests run with nothing skipped and pass.
- [x] **Help and version.** (p2) [feature] (done 2026-11-10 17:24) `-h/--help` on every command with examples,
      `notifyd help [COMMAND]`, `notifyd version`, `-V`.
- [x] **Man page.** (p2) [docs] (done 2026-11-10 17:24) `share/man/man1/notifyd.1`; a test fails when a command or
      option is missing from it or its version is stale.
- [x] **Process name.** (p2) [bug] (done 2026-11-10 17:19) The daemon ran as `python3` in `/proc/PID/comm`, so a second
      daemon reported "owned by python3" and `pgrep notifyd` found nothing; it now sets its name
      with `prctl(PR_SET_NAME)`.
- [x] **notifyd-send and a demo.** (p2) [feature] (done 2026-11-27 12:42) `bin/notifyd-send`: notify-send and
      notify-send.py in one (their spellings, several values per `--hint`/`--action`, escapes),
      flags for notifyd's hints, `--completion`, a `sources.tsv` row in `~/.shell`; `just demo`
      tours fields, styles and rules on a private daemon (`examples/demo.yaml`). Done in 0.34.0.
- [x] **deadd's control hints.** (p3) [feature] (done 2026-11-27 12:49) `~/.shell/scripts/notify-daemon` clears deadd's
      popups with `notify-send.py --hint boolean:deadd-notification-center:true
      string:type:clearPopups`, which notifyd showed as an ordinary notification. A notification
      with that hint is now a control message (`pausePopups`, `unpausePopups`, `clearPopups`,
      `clearInCenter`, `reloadStyle`), carried out in `server.py`, logged, never shown or kept;
      the sender's id is closed at once so `-w` returns. Done in 0.35.0.

### 12. Markup, spec and robustness (completed 2026-11-27)

Found in a review on 2026-11-26 of the code and of dunst, deadd, mako, swaync and wired-notify issues.

- [x] **Invalid markup is flagged.** (p2) [feature] (done 2026-11-26 21:10) Text Pango rejects is shown as typed with
      nothing stripped, plus a `markup error` mark in the popup and center header (tooltip: the
      reason) and a `warn` log line; a bare `<` is escaped like a bare `&`. Done in 0.12.0.
- [x] **`$mod+grave` cannot close the center.** (p2) [bug] (done 2026-11-26 21:10) The center's keyboard grab swallows the
      i3 binding; `center.toggle-key` (default `<Super>grave`) hides it. Done in 0.12.0.
- [x] **`<a href>` links render as escaped text.** (p1) [bug] (done 2026-11-26 22:18) `markup.parses()` uses
      `Pango.parse_markup`, which has no `<a>` (only GtkLabel does), so any link makes the whole
      body fall back to text, now with a `markup error` mark, although `body-hyperlinks` is
      advertised (`server.py:20`) and docs/config.md lists `<a href>`. Validate with `<a>` mapped
      to `<span>` but give the label the original; `activate-link` with an http/https/mailto
      allowlist (GTK opens `file://` too), and keep the click from dismissing the card. Tests in
      popup and center. Upstream: mako#116, swaync#755, deadd PR#94.
- [x] **Malformed `image-data` segfaults the daemon.** (p1) [bug] (done 2026-11-26 22:20) `pixbuf_from_data`
      (`render/gtk.py:56`) hands the sender's rowstride to `Pixbuf.new_from_bytes`, which only
      checks `len >= w*h*channels`; a 10x10 image with a huge rowstride crashed python (exit 139).
      Any session client can kill the daemon. Require `bits == 8`, `channels == 3 + has_alpha`,
      `0 < w,h <= 4096`, `rowstride >= w*channels`, `len >= rowstride*(h-1) + w*channels`; add
      image-data tests (there are none). Upstream: mako#629, swaync#610.
- [x] **HTML named entities break the text.** (p2) [bug] (done 2026-11-26 22:21) `&nbsp;`, `&hellip;`, `&copy;` are not
      Pango entities, so the whole body is shown as typed; a raw `&` inside an attribute
      (`href="?a=1&b=2"`) is not fixed either. Map `html.entities.name2codepoint` names to `&#N;`
      in `markup._normalize` and escape bare `&` in attribute values. Upstream: dunst#1399,
      swaync#16, wired#43.
- [x] **Unknown HTML tags show every tag.** (p3) [feature] (done 2026-11-26 23:24) Decision needed: one `<p>` or `<div>`
      from a web app makes the whole body literal (by design since 0.12.0: nothing is stripped).
      Middle way: unwrap only block tags (`<p>`, `<div>` to newlines) and keep showing the rest as
      typed. Upstream: deadd PR#30, deadd#93.
- [x] **Leading and trailing newlines draw blank lines.** (p3) [bug] (done 2026-11-26 22:50) `'line\n\n'` reaches the
      label unchanged. Strip summary and body edges in `manager.notify`. Upstream: dunst#1559.
- [x] **A renderer exception leaves the manager inconsistent.** (p2) [bug] (done 2026-11-26 22:24) `_show`
      (`manager.py:175`) adds the id to `displayed` before `renderer.show`; when that raises (a
      non-numeric `width` or `image.margin-right`, an unreadable preset raising `OSError` in
      `style_for`) no timer starts and the id holds a `max-visible` slot forever. Catch, log and
      roll back; type-check numeric settings in `config.normalize`.
- [x] **Held-back notifications are lost on shutdown.** (p2) [bug] (done 2026-11-26 22:26) `close_all` covers `displayed +
      waiting` only, so notifications held back by do-not-disturb never reach history or get
      `NotificationClosed` when the daemon stops (`daemon.py:284`); `paused` is not in
      `state.json` either. Close them with reason 4 (or persist the queue) and persist `paused`.
- [x] **Closing a center card sends reason 3.** (p2) [bug] (done 2026-11-26 22:29) The center's close button and `d`
      (`render/center.py`) call `manager.close(nid)`, default CLOSED (3: the sender closed it);
      a user dismissal is DISMISSED (2), as the center's Clear already sends.
- [x] **`history.jsonl` is world-readable.** (p2) [bug] (done 2026-11-26 22:32) `history.py` creates it 0644 under the
      default umask, and it holds full bodies (one-time codes, messages). Create it 0600 and its
      directory 0700.
- [x] **`replaces_id` of a gone notification gets a new id.** (p2) [bug] (done 2026-11-26 22:33) The spec returns a
      non-zero `replaces_id` as is (dunst does); `manager._replace_target` issues a new id, so
      scripts that keep a fixed id (`notify-send.sh -r 100`) lose track. Reuse the id when it is
      free; test `replaces_id` and a stack tag pointing at different open notifications
      (crashed mako). Upstream: mako#167, mako#653.
- [x] **`ctl action` signals keys that were never offered.** (p3) [bug] (done 2026-11-26 22:57) Neither `server.py` nor
      `manager.invoke` checks the key is in `n.actions`; a typo signals the app and closes the
      notification. Refuse unknown keys.
- [x] **Previews run rule commands, sounds and fill history.** (p3) [bug] (done 2026-11-26 22:53) `ctl preview`'s `extra`
      (`daemon.py:204`) sets preset, timeout and skip only, so a sample matching song rules fires
      `run:`, buttons and `sound:`, and five samples land in persistent history. Add `run: None,
      sound: False` and no history.
- [x] **`notifyd send -w` hangs when the daemon goes away.** (p3) [bug] (done 2026-11-26 22:59) `send.py` waits for
      signals from any sender and does not watch `NameOwnerChanged`. Quit when the bus name
      vanishes; subscribe to the owner's unique name.
- [x] **Advertise `sound`; consider `ActivationToken`.** (p3) [feature] (done 2026-11-26 23:26) Sound hints are handled but
      the `sound` capability is not advertised, so clients may play their own too; the spec 1.2
      `ActivationToken` signal before `ActionInvoked` is not sent.
- [x] **Option to ignore an app's own CloseNotification.** (p3) [feature] (done 2026-11-26 23:35) dunst's
      `ignore_dbusclose` as a rule key `ignore-close: true` (`server.py`, manager). Upstream:
      mako#561.
- [x] **Docs misstate which keys a rule can set.** (p3) [docs] (done 2026-11-26 23:35) docs/config.md leaves `center` out
      of the keys rules cannot set; the man page says a rule takes "any of those keys", but
      `position`, `max-visible`, `log`, `click` and `center` are refused (`rules.py:39`).

- [x] **`GLib.unix_signal_add` is deprecated in PyGObject 3.56.** (p3) [chore] (done 2026-11-27 20:42) Ubuntu 26.04's
      PyGObject warns `use GLibUnix.signal_add_full instead` (`daemon.py:199-203`, SIGINT, SIGTERM,
      SIGHUP, SIGUSR1). Use `GLibUnix.signal_add` when `gi.repository.GLibUnix` imports, else the old
      call (24.04 has no GLibUnix), before a later PyGObject removes it.

### 13. Rendering and the center (completed 2026-11-27)

- [x] **The stack can run off the screen.** (p2) [bug] (done 2026-11-26 22:39) `GtkRenderer.layout` sums heights without
      checking the work area, so tall cards (the summary has no line cap) or `max-visible: 0`
      place windows off-screen. Queue what does not fit (`manager._room`) and add
      `title.max-lines`. Upstream: dunst#1533, dunst#625.
- [x] **Icon from the `desktop-entry` hint.** (p2) [feature] (done 2026-11-26 23:14) Electron and browser apps send an
      empty `app_icon` but a `desktop-entry`; fall back to
      `Gio.DesktopAppInfo.new(entry + '.desktop').get_icon()` in `fill`. Upstream: deadd PR#23,
      mako#581, swaync#447.
- [x] **History keeps too little for the center and `pop`.** (p2) [bug] (done 2026-11-26 22:49) `summary_dict` stores no
      `app_icon`, image path or markup mode, so center cards have no icon and render in `full`
      even for `markup: plain` rules, and `pop` brings back a bare notification that misses
      sender rules and reruns `run:`. Store them (optionally a small cached thumbnail of
      image-data) and pass them back on `pop`. Upstream: dunst#1065, mako#542, swaync#163.
- [x] **Fade settings are inconsistent.** (p3) [bug] (done 2026-11-26 23:06) `fade.in` comes from the notification's
      settings but `fade.out` from the global config (`render/gtk.py`), so a rule's `fade.out` is
      ignored, and the fade-in timer is not cancelled on close (it sets opacity on a destroyed
      window). Keep per-window fade state.
- [x] **Generated CSS grows until reload.** (p3) [perf] (done 2026-11-26 23:56) Each distinct style (dunst color hints
      vary per notification) adds a CSS scope that is never pruned, and each one reloads the whole
      provider. Prune to open windows or use per-window providers.
- [x] **Center rebuilds block the main loop.** (p3) [perf] (done 2026-11-26 23:57) Each player PropertiesChanged rebuilds
      the open center with synchronous `ListNames`/`GetAll` per player and two `pactl` runs (1 s
      timeout each); a hung player (or Firefox blocked on a synchronous Notify) freezes popups and
      D-Bus replies. Async calls, cache from signals, debounce. Upstream: astal#204.
- [x] **Symbolic icons are not recolored.** (p3) [feature] (done 2026-11-27 00:02) `load_pixbuf` uses `load_icon`, so
      `*-symbolic` icons keep their dark SVG color on dark cards, and no `GENERIC_FALLBACK`
      (`audio-volume-high-foo`). Use `lookup_icon(...).load_symbolic(fg)`. Upstream: dunst#1481.
- [x] **HiDPI images are blurry.** (p3) [perf] (done 2026-11-27 00:12) Pixbufs load at logical size and ignore
      `get_scale_factor()`; load at size x scale and draw via a cairo surface. Upstream:
      dunst#1470, dunst PR#1566.
- [x] **Remote art timeout and eviction.** (p3) [bug] (done 2026-11-26 23:07) The 3 s timeout in `art.py` is per socket
      operation, so a slow server holds the thread for minutes; cache hits do not touch mtime, so
      the prune evicts oldest-written, not least-used. Total deadline; `os.utime` on hit.
- [x] **Read a cut-off notification in full.** (p3) [feature] (done 2026-11-27 00:17) Bodies stop at `max-lines` (3 in the
      center). Expand on hover, a `click.*: expand` value, and Enter in the center. Upstream:
      dunst#514.
- [x] **Timeout bar.** (p3) [feature] (done 2026-11-27 00:20) A thin bar that drains with the timer and freezes on hover;
      the manager already keeps the deadline. Upstream: dunst PR#1550, deadd#56, swaync#765.
- [x] **`+N` while popups wait.** (p3) [feature] (done 2026-11-27 00:23) dunst's `indicate_hidden`: show how many are
      waiting on the last card; optionally `position.order: newest-first|oldest-first`.
- [x] **Group by app in the center.** (p3) [feature] (done 2026-11-27 00:30) Collapsible per-app groups with a count and
      "clear group". Upstream: swaync#61, mako#234.
- [x] **Filter MPRIS players.** (p3) [feature] (done 2026-11-27 00:25) `center.mpris-ignore: [firefox, chromium]`, so
      browser tabs do not take the now-playing row. Upstream: swaync PR#324.
- [x] **Center buttons that run commands.** (p3) [feature] (done 2026-11-27 00:27) A configured row of buttons or toggles
      (with a state command), e.g. wifi, bluetooth, displayd layouts. Upstream: swaync
      buttons-grid, swaync#277.
- [x] **Accessibility.** (p3) [feature] (done 2026-11-27 20:43) Set an ATK role and accessible name and description on
      popups so Orca announces them; there is no `get_accessible` call today. Upstream: wired#20,
      swaync#48. Done in 0.41.0.
- [x] **`fgcolor` leaves the title and header in the preset's colors.** (p3) [bug] (done 2026-11-27 12:49) dunst's
      `fgcolor` hint (`notifyd-send --fg`) maps to the style key `foreground` only
      (`rules.py:38`), but presets give `title`, `appname` and `time` their own `color`, which
      win: `--fg '#1a1b26' --bg '#e0af68'` draws a dark body under a light title and a cyan app
      name, both unreadable on the orange. dunst colors all the text. Set `title.color`,
      `appname.color` and `time.color` from it too (the latter two dimmed by opacity), keeping
      a rule's explicit colors on top. Done in 0.35.0: it colors every part and urgency (app name
      and time at 0.75 opacity); a matching rule's `foreground` still wins over it entirely.

- [x] **More presets and a side-by-side preview.** (p3) [feature] (done 2026-11-27 13:06) Eleven presets from a survey of
      dunst, mako, swaync, wired and xfce4-notifyd themes (Catppuccin, Dracula, Gruvbox, Nord, Rosé
      Pine, Kanagawa, One Dark, Solarized, swaync, xfce Retro); `just preview` shows them all at once,
      one private daemon per column. Done in 0.36.0.
- [x] **`test_center_keyboard` is flaky under load.** (p3) [test] (done 2026-11-27 20:42) It failed once in a full run
      while another project's suite ran alongside (`center.cards[0]` was not the open `h4` card,
      tests/test_center.py:627 script line 72), and passed 3 of 3 alone. Likely a timing assumption
      about when the center rebuilds; wait for the rebuild (pump events until the cards change)
      instead of a fixed number of iterations.

### 14. Behavior and scripting (completed 2026-11-27)

- [x] **Fullscreen policy.** (p2) [feature] (done 2026-11-26 23:19) Override-redirect popups cover fullscreen video and
      games; `importer.py` already reports dunst's `fullscreen` as unsupported. Watch
      `_NET_ACTIVE_WINDOW` for `_NET_WM_STATE_FULLSCREEN` and add a rule key `fullscreen:
      show|delay|pushback` plus a `match: {fullscreen: true}` field. Upstream: dunst#553,
      dunst PR#1539, mako#535, swaync#256.
- [x] **Pause while the screen is locked.** (p2) [feature] (done 2026-11-26 23:22) Popups can stack above i3lock; hold them
      back while logind `LockedHint` or `org.freedesktop.ScreenSaver` says locked and replay on
      unlock through the pause path (`pause-when-locked`). Upstream: dunst#1495, wired#12,
      swaync#496.
- [x] **Per-rule position or a second stack.** (p3) [feature] (done 2026-11-27 21:12) Rules cannot set `position`, so a
      volume OSD cannot sit centered while chat stays top-right: one stack per anchor. Needs a
      design note first (`layout`). Upstream: dunst#265, dunst#1561.
      Done in 0.47.0: a rule's `position` makes a stack per distinct position, each with its own
      `max-visible` room, waiting order and `+N`.
- [x] **Monitor by name; follow keyboard focus.** (p3) [feature] (done 2026-11-27 20:54) `position.monitor` is an index
      that moves when displayd changes the layout; match `Gdk.Monitor.get_model()` and add
      `follow: focus` (the active window's monitor). Upstream: dunst#1398, dunst#1545, deadd#196. Done in 0.44.0.
- [x] **Script filters that rewrite a notification.** (p3) [feature] (done 2026-11-27 21:00) A rule key `filter: CMD` run
      synchronously with a short timeout, merging the JSON it prints (summary, body, progress,
      hints). Upstream: deadd#215, dunst#1494. Done in 0.45.0 (async: the popup waits, D-Bus does not).
- [x] **Hooks on more events; `click.*` commands.** (p3) [feature] (done 2026-11-27 20:48) `run:` fires on arrival only:
      `run-on: [receive, action, close]`, and a click value `exec: CMD` with the `NOTIFYD_*`
      environment. Upstream: swaync#388, mako#38, swaync#226. Done in 0.43.0.
- [x] **Drop specific actions with a rule.** (p3) [feature] (done 2026-11-27 20:46) `hide: [actions]` drops all; add e.g.
      `actions: {drop: [settings]}` for Chromium's "Settings". Upstream: swaync PR#654. Done in 0.42.0.
- [x] **Action icons.** (p3) [feature] (done 2026-11-27 14:49) Advertise `action-icons` and use
      `Gtk.Button.new_from_icon_name` when the hint is set. Upstream: deadd PR#116. Done in 0.37.0.
- [x] **Inline reply.** (p3) [feature] (done 2026-11-27 21:23) Advertise `inline-reply`, show an entry for that action (the
      center already grabs the keyboard) and emit `NotificationReplied`; KDE Connect and chat apps
      use it. Upstream: swaync PR#221, astal#250.
      Done in 0.48.0: the field is on the center card; a popup's Reply opens the center on it.
- [x] **Timed do-not-disturb; close by criteria; missed count.** (p3) [feature] (done 2026-11-27 21:07) `ctl mode dnd
      --for 1h` (kept in `state.json`), `ctl close --app X`, and a "missed N" count in `ctl bar`
      since the center was last opened. Upstream: mako#278, mako#358, swaync#214.
      Done in 0.46.0: `ctl pause --for` (do not disturb is pause here), `ctl mode NAME --for`,
      `ctl close --app ...`, and `{missed}` in `ctl bar --format`.
- [x] **Copy a one-time code.** (p3) [feature] (done 2026-11-27 21:47) Detect an OTP code in the body and add a "Copy
      123456" button (`Gtk.Clipboard`). Upstream: swaync#766. Done in 0.49.0 (`copy-code`).

### 15. Review of 0.40-0.49 (completed 2026-11-27)

- [x] **A timed pause that ran out while notifyd was down shows ghost popups.** (p2) [bug] (done 2026-11-27 22:30)
      `Manager.__init__` restores the held ones, then `_restore_timers` resumes (`manager.py:122`),
      before `daemon.py:201` attaches the GTK renderer and `:204` the server: they land in
      `displayed` with timers but no window, take max-visible room, expire unseen into `missed`, and
      send no NotificationClosed. Defer the resume (and the timed mode switch) until the daemon is
      wired, e.g. a `Manager.start()` the daemon calls after attaching both.
- [x] **A replacement still in its filter is lost when the old one closes.** (p2) [bug] (done 2026-11-27 22:50) B replaces A
      (same id) and waits for its filter; A expires or is dismissed: `close(A)` pops
      `filtering[A]` too (`manager.py:409`), so B never shows though its sender holds that id.
      `close()` should only drop a pending filter when nothing with that id is active, or admit B
      as a new notification when its target is gone (as `_filtered` already does).
- [x] **A reload leaves open popups in the old corner.** (p2) [bug] (done 2026-11-27 22:55) `position` became a
      per-notification setting (0.47.0) but is not in `RELOAD_LOOK` (`manager.py:803`), so after a
      change to `position.anchor` and `ctl reload` open, waiting and held ones keep the old stack while
      new ones start another. Carry `position` over on reload like the look.
- [x] **`copy-code` false positives.** (p2) [bug] (done 2026-11-27 22:57) `one_time_code` (`markup.py`) matches code words
      inside words and next to unrelated numbers: "Barcode 123456 scanned", "Security update 2024
      available", "Call 555-1234 to verify", "Downloaded 2048 tokens" all give a Copy button, and with
      it as the only action `click.right: default-action` copies and closes. Word boundaries on the
      code words, drop the broad ones (security, token, login) unless "code" follows, and skip
      4-digit years 19xx/20xx and phone-shaped 3-4 splits next to "call".
- [x] **A replace that moves a notification to another stack does not refill the one it left.** (p3) (done 2026-11-27 22:55)
      [bug] `_replace` (`manager.py:278`) neither rechecks room in the new stack nor calls
      `_fill_waiting` for the old: with `max-visible: 1` the old stack stays empty while its
      waiting one keeps waiting, and the next arrival jumps ahead of it.
- [x] **Notifications in their filter are invisible to replace, dedup, list and close.** (p3) [bug] (done 2026-11-27 22:50)
      `_replace_target` only looks in `active`, so stack-tag and group-by replacements arriving within
      `filter-timeout` each get a popup; `close_all`, `close_matching` and `shutdown` skip them
      (one shows after "close all"; shutdown sends no NotificationClosed for it). `pop()` also lacks
      `'filter': None` in `extra`, so a popped entry is filtered a second time.
- [x] **A very long `--for` breaks the state.** (p3) [bug] (done 2026-11-27 22:56) `GLib.timeout_add` overflows past about
      49 days (`ctl pause --for 1200h`): `pause_until` is set but `paused` stays False. Cap `--for`
      (say 30 days) in `duration_seconds` and set state only after the timer is made.
- [x] **README is behind.** (p3) [docs] (done 2026-11-27 22:58) It lists neither the dunst importer nor 0.40-0.49 (filters,
      per-rule stacks, inline reply, timed do not disturb, copy-code); `docs/design.md:33`'s pipeline
      has no filter step.
- [x] **One-time codes linger on the clipboard.** (p3) [feature] (done 2026-11-27 22:58) copy-code puts the code in the
      clipboard and the primary selection with no expiry, where a later middle click pastes it.
      Clear both after a minute (only if they still hold the code), like password managers do.

### 16. Review of 0.49.1-0.51.0 and older modules (completed 2026-11-28)

- [x] **A color hint can inject CSS into every popup.** (p1) [bug] (done 2026-11-27 23:43) `hint_style` (`rules.py:176`) puts
      the `bgcolor`/`fgcolor`/`frcolor`/`hlcolor` strings into the style unchecked and `render/css.py`
      writes them raw into the screen-wide provider: `-h 'string:bgcolor:red; } * { opacity: 0; } .zz {'`
      hides every later popup (critical too) and the center; a malformed one (`red}}{{`) fails
      `load_from_data` and drops all styles. Accept a hint only when `Gdk.RGBA.parse` takes it (or a
      strict #rgb/rgba() pattern), and validate style values from the config (`radius: "5 px"` breaks
      all styles the same way) into a ConfigError. Done in 0.51.1: hints must be colors (`css_color`),
      no CSS value can end its rule, and each style's CSS is parsed alone first, so a bad config value
      costs only its own notifications their style (logged) instead of a ConfigError.
- [x] **The sender's close leaves its filtered update to show.** (p2) [bug] (done 2026-11-27 23:45) Since 0.49.2 `close()` keeps
      a pending replacement unless `pending_too`; `sender_close` and `ctl close ID` (`server.py:283`) do
      not pass it, so CloseNotification(1) right after an update of 1 with a `filter:` sends
      NotificationClosed(1) and then shows the update as a new popup the app thinks is gone. Pass
      `pending_too=True` there; keep the pending one only on expiry and the user's dismissal.
- [x] **Shutdown signals a held notification twice.** (p2) [bug] (done 2026-11-27 23:45) Paused, id 1 held, its update in its
      filter, the daemon stops: `shutdown` pops 1 and sends UNDEFINED, then `close_all` sees
      `filtering[1]` and sends CLOSED too (and the update goes into history while the original is saved
      as held). Drop pending filters first in `shutdown` (or skip ids the held loop handled).
- [x] **A bad timer in state.json stops the daemon from starting.** (p2) [bug] (done 2026-11-27 23:45) `_restore_timers` (via
      `start()`, unguarded at `daemon.py:205`) does not apply `MAX_TIMED`; a `mode_until` far ahead
      (written by 0.49.0 after a failed `--for 100d`) raises OverflowError on every start. Clamp or skip
      out-of-range values there and log a warning.
- [x] **History settings and files can crash the daemon.** (p2) [bug] (done 2026-11-27 23:46) `history.size` is not checked
      (`size: -1`, `abc`, `history: 5` crash at start; on reload `self.config` is set before `resize`
      raises, half applying it; `size: null` is unbounded and rewrites the file every 2 appends). A
      non-UTF-8 byte in history.jsonl raises UnicodeDecodeError (`history.py:27` catches OSError only);
      non-object lines and entries without `id` or with an odd `urgency` break `remove`, `pop` and the
      center rebuild (`manager.py:812`, `:847`). Validate `history.size` in config.py and every entry on
      load (skip and warn).
- [x] **A non-UTF-8 config file crashes instead of a ConfigError.** (p2) [bug] (done 2026-11-27 23:46) `config.py:290` catches
      OSError only (presets handle it at :344); on start and on `ctl reload`.
- [x] **notifyd-send's /tmp fallback can be pointed at another file.** (p2) [bug] (done 2026-11-27 23:49) Without
      `XDG_RUNTIME_DIR` `send.py:139` uses `/tmp/notifyd-UID` (`mkdir(exist_ok=True)`, owner not
      checked) and writes `send-ids.tmp` by a fixed name: another local user can pre-create it and plant a
      symlink that `--replace-name` truncates. Check the directory is ours and 0700, write with
      `O_EXCL` / a random temp name; concurrent `--replace-name` calls also lose ids (lock the file).
- [x] **The log file is world-readable.** (p2) [bug] (done 2026-11-27 23:49) `log.py:111` opens it with `open(path, 'a')`
      (0644 under the usual umask) though it holds summaries and bodies, one-time codes too; use
      `files.py`'s private mode (0600).
- [x] **copy-code picks the wrong number or a non-code.** (p2) [bug] (done 2026-11-27 23:51) `_CODE_AFTER` takes the first
      number after the word: "Your OTP for txn of Rs 5000 is 482913" copies 5000 (Indian bank SMS use
      this form), "OTP for transaction of INR 2,500.00 at AMAZON is 482913" finds nothing; "Zip code
      90210", "Error code 5003", "code review for PR 4821", "can you pin the 2023 roadmap?" get a button.
      Prefer a number after "is"/":" following the word, skip amounts after currency words, and require
      "code" not be preceded by zip/error/status/area/review. Lost since 0.49.5: "Your token is 482913",
      "Enter 482913 to verify your account".
- [x] **notifyd-send gives tracebacks for out-of-range numbers.** (p3) [bug] (done 2026-11-27 23:52) `-r -5`, `--close -1`,
      `-t 3000000000`, `byte:x:300`, `int:x:1e11` raise OverflowError, and an ids file holding `[]` or
      `{"x":"a"}` TypeError/ValueError (`send.py:153`, `:364`); turn them into usage errors.
- [x] **A sound-file hint can pass options to the player.** (p3) [bug] (done 2026-11-27 23:52) `effects.py:126` runs
      `[paplay, value]` without `--`, so `--server=...` is an option; `file://` URIs are not
      percent-decoded (`%20` paths fail). Add `--`, refuse values starting with `-`, unquote URIs.
- [x] **Odd MPRIS metadata breaks the center.** (p3) [bug] (done 2026-11-27 23:54) A non-dict `Metadata`, a non-str title or
      album, or an artist list with non-str items make `rebuild` fail while that player is active
      (`mpris.py:47`, `center.py:599`); coerce or drop them. `mpris:artUrl` lets any local MPRIS client
      make notifyd fetch any http URL, localhost included: allow only https, or not loopback/private
      addresses. Done in 0.51.7 (metadata coerced). artUrl kept as is: a local MPRIS client that can
      make notifyd fetch a URL can fetch it itself, so a block adds no protection and would break
      covers from a media server on the LAN (http://192.168...).
- [x] **A filter whose grandchild holds stdout hangs that notification.** (p3) [bug] (done 2026-11-27 23:52) After the timeout
      `effects.py:94` calls `communicate()` without a timeout: a setsid'd grandchild keeping the pipe
      blocks the thread and the notification stays in `filtering`, never shown. Answer first, then reap
      with a timeout (or close the pipes).
- [x] **Small robustness gaps.** (p3) [bug] (done 2026-11-27 23:54) Two art downloads can prune at once and lose a finished
      download to a vanished `stat()` (`art.py:111`); the `_desktop_icons` cache grows with every
      distinct `desktop-entry` (`images.py:92`; bound it); CloseNotification of an unknown id returns
      success where spec 1.2 asks for an empty D-Bus error; the deadd importer gives tracebacks for
      `default-timeout: 5s`, a non-mapping `match`, a top-level list or bad YAML, and reports
      `notification-center` twice. Done in 0.51.7, except CloseNotification: an unknown id still
      returns success on purpose, as dunst does, since clients close notifications that already expired
      and an error only puts warnings in their logs.
- [x] **The default-action key takes empty keys and a lone reply.** (p3) [bug] (done 2026-11-28 00:09) `default_target`
      (`manager.py:517`) counts a sender's action with key `''` as its single action (ActionInvoked(id,
      '') goes out) and a lone `inline-reply` as the default (the key opens the reply field instead);
      "newest" is the most recently shown, so one that waited can outrank newer ones. Skip empty keys;
      decide whether a lone reply should count.
- [x] **A clipboard manager keeps the copied code.** (p3) [bug] (done 2026-11-28 00:09) When CopyQ or clipit re-owns CLIPBOARD
      with the same text, `copy_text`'s timer finds the code there but `clear()` does nothing (notifyd
      no longer owns it), so it stays; `wait_for_text` also runs a nested loop inside a timeout. Set the
      clipboard to an empty string when it still holds the code, and read it asynchronously.
- [x] **A reload or replace can overfill a stack.** (p3) [bug] (done 2026-11-28 00:09) `_fill_waiting` runs before
      `renderer.reload()` (stale measurements), and nothing moves notifications back when a new
      `position` puts them in a stack already at `max-visible` (also `_replace`'s move; noted in
      0.49.3). Re-place after the renderer reloaded and queue the newest overflow.
- [x] **Test runs bury notifyd's warnings under PyGObject's.** (p3) [chore] (done 2026-11-28 00:09) All ~50 warnings per run
      are gi's own (asyncio policy, `unix_signal_add_full`); filter `ignore::DeprecationWarning:gi.*`
      and `PyGIDeprecationWarning` in `pyproject.toml` so one from notifyd shows.

### 17. Review of the renderer, the center and the config contracts (completed 2026-11-28)

- [x] **A rule's `body: {max-lines: N}` breaks every notification it matches.** (p1) [bug] (done 2026-11-28 01:48) `body` is
      also a rewrite key (`rules.py:44`), so the mapping becomes a format template and `resolve` raises
      `ValueError: Space not allowed in string format specifier` on each Notify; `notifyd check` says
      ok, and the docs say a rule takes any key above, `body.max-lines` included. Tell the two apart by
      type (a mapping is the setting, text the rewrite) and validate rewrite templates in `check`
      (`summary: 'set {x'` passes and fails at runtime).
- [x] **The center hides itself when a popup or its own overlay opens under the pointer.** (p2) [bug] (done 2026-11-28 01:50)
      `on_leave` (`center.py:226`) treats the LeaveNotify X sends when another of notifyd's windows maps
      under the pointer as a real leave: a popup arriving over the center's corner (they overlap), or
      `?`/`i` opening the help or details under it, closes the center, overlay and keyboard grab. Hide
      only when the pointer is really outside the center's rectangle (`x_root`/`y_root`).
- [x] **`ctl preset NAME` leaves open popups in the old preset.** (p2) [bug] (done 2026-11-28 01:50) `set_preset`
      (`daemon.py:101`) changes the config and reloads the renderer, but `style_for` reads each
      notification's own `settings['preset']`, which only `Manager._restyle` updates; open, waiting and
      held ones keep the old look (`presets --pick` too). Go through `Manager.reload`'s path.
- [x] **`notifyd check` passes settings that fail at runtime.** (p2) [bug] (done 2026-11-28 01:52) `max-visible: many` (every
      Notify raises TypeError, `manager.py:313`), `stack-duplicates: "no"` (truthy), `position.margin:
      '30 5'`, `center.width`/`center.cards: lots`, `center.side: middle`, `click.left: open-it` (does
      nothing), `log.level: chatty`; a rule's unknown `preset` (warns, then falls back to deadd, not the
      configured preset); and `check -c /typo/path.yaml` says ok (a missing explicit path becomes the
      defaults). Check types and choices for every key, and make a missing explicit path an error.
- [x] **The volume row goes missing after a quick open and close.** (p3) [bug] (done 2026-11-28 02:00) When pactl answers while
      the center is hidden, `on_volume_level` (`center.py:281`) records the level but does not mark the
      center dirty, so the next open only updates live parts and the row never appears (a stale row stays
      when pactl goes away). Set `dirty` when the row appears or goes, visible or not.
- [x] **`notifyd check` exits 1 for errors, not 2.** (p3) [bug] (done 2026-11-28 01:52) The help and man page say errors exit 2;
      `load_or_exit` raises `SystemExit(str)` (exit 1, as for warnings). Exit 2 as documented.
- [x] **Rules accept history settings that only work globally.** (p3) [bug] (done 2026-11-28 02:00) `history.size` and
      `history.persist` in a rule are ignored (only `history.keep` is per notification); `persist` is
      also read only at start, not on reload. Refuse them in rules, or document it.
- [x] **`ctl bar` small issues.** (p3) [bug] (done 2026-11-28 02:00) An unknown placeholder (`--format '{locked}'`) gives a
      KeyError traceback; with `--follow` `{shown}` goes stale (no update on dismissed/closed events);
      `{shown}` alone never shows (the idle text wins). Error on unknown placeholders, add the close
      events, and count `shown` as something to show when the format uses it.
- [x] **History cards' styles churn the CSS provider.** (p3) [perf] (done 2026-11-28 02:00) `prune_styles` keeps only window and
      center scopes, so with more than 8 distinct history styles each popup close drops the cards' scopes
      and the next rebuild adds them back one by one, reloading the provider each time (cards flash
      unstyled). Count the open center's card scopes as used, and add a batch of scopes with one load.
      Also check 0.51.1's premise: GTK 3.24 may keep the other scopes when one fails to parse, so
      `checked_css` may guard less than its changelog says; the center path skips it. Done in 0.52.1;
      the premise holds (GTK 3.24 dropped a good scope loaded with a bad one, for a bad unit and for
      stray braces), so `checked_css` stays.
- [x] **The open center is not moved when the monitors change.** (p3) [bug] (done 2026-11-28 02:00) `on_monitors_changed`
      (`gtk.py:398`) lays the popups out again but leaves an open center at the old geometry.
- [x] **Docs drift.** (p3) [docs] (done 2026-11-28 02:00) The `--fg/--bg/--frame/--highlight` row sits after the inline-reply
      paragraph in docs/config.md (stray text); the Control list and `cli.py`'s docstring leave out
      `reply`; `rules --timeout` takes ms only while everything else takes durations; the man page says
      `fade` is in ms though it takes durations.

### 18. Review of the daemon lifecycle, 0.51.9-0.52.1 and the documented CLI (completed 2026-11-28)

- [x] **Saving the config in an editor reloads the defaults first.** (p2) [bug] (done 2026-11-28 02:47) An editor that saves by
      renaming the old file and writing a new one (vim's backup-then-write), or rm and recreate, fires
      `watch_config` (`daemon.py:155`) while the file is missing; `load_config` takes a missing file as
      the defaults, so for a moment rules and preset are the defaults, open popups are restyled twice,
      and `history.resize(100)` cuts a larger history (250 became 100; the file loses them at its next
      rewrite). Skip watcher events while the path is missing, and debounce them (one save made three
      reloads).
- [x] **`--replace` loses the old daemon's last history entries and state.** (p2) [bug] (done 2026-11-28 02:47) The new daemon
      loads history.jsonl and state.json before it owns the bus name (`daemon.py:187`); the old one's
      `shutdown()` then appends its open notifications and saves state, which the new one never reads
      (4 lines in the file, 1 in memory; a `ctl forget` rewrote it to 0). Load history and state after
      owning the name, or reread them on NameAcquired.
- [x] **`ctl preset` drops the open center's styles.** (p2) [bug] (done 2026-11-28 02:47) `Manager.restyle` (0.51.10) reloads the
      renderer, which clears `styles` and loads only the popups' CSS, but emits no event, so an open
      center is not rebuilt: its panel and cards fall back to the theme until something else rebuilds it.
      Mark the center dirty (or emit the event) in `restyle`.
- [x] **A replaced systemd daemon restarts every 5 s for good.** (p2) [bug] (done 2026-11-28 02:47) With `notifyd daemon
      --replace` running in the foreground (the README suggests it), the unit's daemon exits and
      `Restart=always`/`RestartSec=5` starts it again and again (under the start limit); each one loads
      state.json, restores held ones and rewrites it in `shutdown()` though it never owned the name.
      Save state only after owning the bus name, and use `Restart=on-failure` with a clean exit when
      the name is taken.
- [x] **`ctl` usage errors exit 1, not 2.** (p3) [bug] (done 2026-11-28 02:58) The man page says 2 for usage errors; `close` with
      neither id nor fields, `close 5 --app x`, `forget` with no argument, `mode --for` without a name and
      `pause --for 10`/`bogus` exit 1 (`SystemExit(str)`, `cli.py:47`, `:97-132`). `ctl forget 9999`
      prints `forgot 0` and exits 0 while `pop`/`close`/`action` of an unknown id exit 1. `pause --for
      never` is refused although the error text suggests "never"; `resume --for` shows the top-level usage.
- [x] **`import deadd` drops the popup margins without a note.** (p3) [bug] (done 2026-11-28 02:58) deadd keeps
      `notification.popup.margin-top`, `margin-right` and `margin-between` (the reference config has 50,
      50, 20); the importer reads only the top-level margins (`importer.py:42`, `:58`), so they become
      `[0, 0]` and no gap, with no `note:`. Map them to `position.margin` and `gap`; `--css` with a
      missing path is also ignored silently.
- [x] **Small CLI and daemon gaps.** (p3) [bug] (done 2026-11-28 02:58) `notifyd help ctl <TAB>` completes top-level commands in
      bash and fish; the man page's `rules` says `--timeout ms` (it takes durations); no session bus gives
      a raw GError traceback (`daemon.py:199`); the logind lock check is a 500 ms `call_sync` on the main
      loop every 2 s (`effects.py:229`; make it async); `ctl bar` refuses a valid `{shown:02d}` and misses
      `{shown:>2}` when deciding whether to show; a symlinked config is not followed by the file monitor.

### 19. Senders that keep a notification up to date (completed 2026-12-02)

- [x] **Actions without waiting.** (p2) [feature] (done 2026-12-02 23:27) `notifyd-send` waits for an action whenever
      it is given one (`-A`), so a sender cannot update a notification in place (`-r ID`) and
      keep its buttons: each update would block. test-progress's notify layout (a run's
      progress with a Stop button, updated each second) sends its updates over D-Bus with
      gdbus instead. Add `--no-wait` (send the actions, print the id with `-p`, return).
- [x] **Wait on an existing notification's actions.** (p2) [feature] (done 2026-12-02 23:27) `notifyd-send --listen ID`
      (with `--dont-quit-on-action`): print the key of each action invoked on notification ID
      until it closes, without sending anything. With `--no-wait` that splits sending from
      waiting: one long-lived listener, any number of updates.
- [x] **Keep actions across a replace that names none.** (p3) [feature] (done 2026-12-02 23:27) A replace (`-r ID`)
      without actions drops the buttons. A hint (`x-notifyd-keep-actions`) or a flag that
      keeps the notification's actions would let a progress update leave them alone.

### 21. Progress bar styles (completed 2026-12-02)

- [x] **Gradient, striped and animated bars.** (p2) [feature] (done 2026-12-02 23:43) `progress.fill` (solid, gradient over
      `colors` laid out across the trough, striped) and `progress.animation` (shimmer, flow, pulse),
      drawn with cairo (`StyledProgressBar`) and phased from the clock, so the per-update rebuild does
      not restart them; popups only, still at 100; `--highlight` recolors; `notifyd check` warns.
- [x] **Bar styles in the demo.** (p3) [docs] (done 2026-12-02 23:43) `tools/demo.sh --section progress` shows a gradient,
      shimmer, flow and pulse bar from `examples/demo.yaml` rules.

### 20. Tests (completed 2026-12-02)

- [x] **Center test runs at its timeout.** (p2) [test] (done 2026-12-02 23:56) `test_center_mode_picker_volume_row_and_grab_leave`
      (tests/test_center.py:280) runs one GTK script under a 30 s subprocess timeout and takes 25-27 s
      alone, so it times out whenever the machine is busy (seen 2026-12-02, also on the tree before
      0.53.0). Split the script (picker/volume, history cards, cover art) into separate runs, or cut
      its waits (the 3 s `rebuilt`/`wait_for` ceilings, the 300 ms spins); raising the timeout alone
      only hides how slow it is. Done: three tests (picker/volume/grab, history cards, now-playing
      and cover art) on one shared Xvfb, 10-13 s each at load 63, and the art server polls every
      50 ms (its shutdown took 1.6 s).

### 22. Popups under the pointer, button size (completed 2026-12-03)

- [x] **Popups opened under a resting pointer never expire.** (p1) [bug] (done 2026-12-03 05:36) KDE Connect Gmail popups
      (tall: 13-line bodies, two actions) stayed up for minutes until clicked: they opened under the
      pointer, GTK sent an enter, and `on_enter` held the clock until the pointer left. Done (0.55.0):
      the clock stops on the first pointer motion over the popup (`on_popup_motion`), not on enter.
- [x] **Smaller buttons.** (p2) [feature] (done 2026-12-03 05:36) Action buttons took the GTK theme's minimum height. Done
      (0.55.0): 1x6 px padding, labels at 90%, no minimum; `button.padding` and `button.size` style keys.

### 23. Review of 0.52.2-0.55.1: bugs (completed 2026-12-04)

- [x] **A popup left from one of its buttons stays held forever.** (p1) [bug] (done 2026-12-04 22:10) Regression from 0.55.1.
      A button's input window is a sibling of the popup's event box, so leaving the popup straight
      from a button sends the event box nothing: only the toplevel gets a leave (detail virtual).
      `manager.release` never runs, the clock stays stopped and the body stays expanded until the
      pointer crosses the popup again. Reproduced under Xvfb with xdotool (hover, button, 200 px out:
      hovered, expanded, no timer). Fix: in `new_window` (render/gtk.py) add the leave mask to the
      toplevel and connect its `leave-notify-event` to `on_leave` (the INFERIOR filter and
      `pointer_inside` already drop the leaves that are not real). Test with real pointer motion
      (xdotool), since the synthetic-crossing test in test_gtk_features.py cannot catch it.
- [x] **`--replace` still loses the old daemon's last history and state.** (p2) [bug] (done 2026-12-04 22:20) daemon.py:140-145
      loads saved history and state in the `acquired(BUS_NAME)` callback on the belief that the
      old daemon has saved by then; with REPLACE the bus hands the name over at once and only then
      sends the old one NameLost, so its shutdown writes race the new daemon's read.
      test_daemon.py:956 (`replace_keeps`) reportedly fails about 3 in 26 runs (once missing
      'open one'); `state.json` (pause, mode, held) races the same way. Fix: note the old owner
      (GetNameOwner) before requesting the names and wait (about 3 s at most) for it to vanish
      before `load_saved()`, or add a SaveAndQuit control call and request the names after it replies.
- [x] **`notifyd ctl forget 0` wipes the whole history.** (p2) [bug] (done 2026-12-04 22:14) cli.py:132 sends `Forget(0)`
      for id 0, and server.py:302 turns `0 or None` into forget-all, so a script's `forget "$id"`
      with an empty or zero id drops every entry. Fix: reject ids below 1 in the CLI (exit 2), and
      give forget-all its own method or flag instead of overloading 0.
- [x] **`ctl` tracebacks on negative ids and on an unreachable session bus.** (p3) [bug] (done 2026-12-04 22:14)
      `ctl forget -1` / `ctl close -5` raise OverflowError from `GLib.Variant('(u)')`
      (cli.py:626-644 use plain `type=int`), and any `ctl` with a stale DBUS_SESSION_BUS_ADDRESS
      dies with a raw GLib.GError (cli.py:72). Fix: reuse send.py's `bounded_int` for ctl ids, and
      catch the bus error in `control_call` as an exit-1 message.
- [x] **Preset edits no longer reload when there is no config file.** (p3) [bug] (done 2026-12-04 22:21) Since 0.52.1 the
      presets-directory monitor shares the config's `changed` handler, and `settled()` reloads only
      `if path.exists()` (daemon.py:168-194), so a user on defaults saving
      ~/.config/notifyd/presets/x.yaml gets no reload. Fix: apply the existence check only to
      events from the config file itself.
- [x] **A filter printing NaN or Infinity for progress loses the notification.** (p3) [bug] (done 2026-12-04 22:22)
      `json.loads` accepts NaN and 1e400; `int()` on them raises in rules.py:284 after `_filtered`
      (manager.py:182-190) has dropped the `filtering` entry, so the notification is never admitted,
      no NotificationClosed goes out, and a `notifyd-send -w` on it hangs. Fix: require
      `math.isfinite` and clamp to 0-100, and wrap `apply_filter` so an error admits the
      notification unchanged with a warning.
- [x] **`notifyd-send --listen ID` misses a notification still in its filter.** (p3) [bug] (done 2026-12-04 22:23)
      `listing()` (manager.py:991) leaves out `self.filtering`, so the README's
      `id=$(notifyd-send -p --no-wait ...); notifyd-send --listen "$id"` exits 1 when a `filter:`
      rule matched. Fix: list them with `state: filtering`. Also reject `-A`, `-r`, `-u`,
      `--no-wait`, `-w` and `--keep-actions` with `--listen` (now silently ignored).
- [x] **Replacing a held-back notification is not saved, and a critical update stays held.** (p3) (done 2026-12-04 22:23)
      [bug] `_replace` (manager.py:320-336) swaps `active[id]` without `_save_state()`, so a restart
      during do-not-disturb restores the stale text; and an update raising urgency to critical stays
      held (or fullscreen-deferred) although a new critical one shows at once. Fix: save state when
      the id is held back, and move a critical update that is only paused to `_place(n)`.
- [x] **A replaced, hovered popup collapses and stays collapsed while the pointer rests.** (p3) [bug] (done 2026-12-04 22:24)
      `fill()` discards `expanded` and the new event box's enter only records `entered`, so the
      body stays cut at max-lines (and the clock stays held) until the pointer moves. Fix: in
      `on_enter` or `update()`, expand at once when `nid in self.manager.hovered`.
- [x] **LockState reports unlocked on its first poll, also after a reload.** (p3) [bug] (done 2026-12-04 22:24)
      `logind_locked()` returns the previous async answer and a new LockState starts with
      hint False (effects.py:224-245); `check_lock` (daemon.py:253-259) builds a new one whenever the
      lock-process list changes, at startup and on reload. Locked by logind's LockedHint alone,
      held-back popups show over the lock screen for one poll (2 s). Fix: keep the LockState across
      reloads and update only its processes, or answer the manager's current state until the first
      reply arrives.
- [x] **Animated progress bars redraw 30 times a second at 0%.** (p3) [perf] (done 2026-12-04 22:25) The tick is added
      whenever fraction < 1 (render/gtk.py:174-198) but `on_draw` draws nothing at 0, so a queued
      download under shimmer/flow/pulse repaints its composited window for its whole life. Fix: tick
      only while 0 < fraction < 1.

### 24. Review of 0.52.2-0.55.1: docs and tests (completed 2026-12-04)

- [x] **design.md names a top-level `size` key; it is `width`.** (p2) [docs] (done 2026-12-04 22:30) design.md:43; config.py:26.
      Unknown keys warn and are dropped since 0.52.0, so a reader copying it gets nothing. Fix:
      list the real top-level keys.
- [x] **design.md describes things never built.** (p3) [docs] (done 2026-12-04 22:30) A control socket (line 23: control is
      D-Bus only), a "pause level" (34), `<s:accent>` markup (54: only `<span class=...>`), and
      `notifyd watch` (62: it is `notifyd ctl watch`). Fix: update those lines or mark the doc as
      the original design.
- [x] **Man page: `ctl status` and `ctl list` fields are incomplete.** (p3) [docs] (done 2026-12-04 22:31) notifyd.1:290 lists
      six status fields; `status()` (manager.py:999-1013) also returns locked, mode, mode_until,
      paused_until, missed, deferred and history. notifyd.1:293 leaves out `state: fullscreen`
      (manager.py:993). Fix: add them.
- [x] **Stale code comments in cli.py and config.py.** (p3) [docs] (done 2026-12-04 22:31) The cli.py module docstring omits
      `notifyd icons` and `ctl bar --format/--idle/--offline`; the `hide` comment (config.py:42)
      lists 6 parts of the 8 in `HIDE_PARTS`.
- [x] **No test for `import -o` / `--force`.** (p2) [test] (done 2026-12-04 22:30) cli.py:468-470: the refusal to overwrite,
      `--force`, and `-o config` resolving under XDG_CONFIG_HOME are never exercised.
- [x] **No test for `center.mpris-ignore`.** (p2) [test] (done 2026-12-04 22:30) Only its config shape is tested;
      `mpris.pick(states, ignore)` (mpris.py:69-74), the case-insensitive filter and the choice
      among players, is not. A pure unit test fits test_unit.py.
- [x] **No tests for `center.hide-on-leave: false`, symlinked-config reload, `ctl bar --offline`.** (done 2026-12-04 22:30)
      (p3) [test] center.py:231's branch; daemon.py:184 (0.52.2: a symlinked config's target is
      watched too: edit the target, expect one reload); cli.py:253/677 (no daemon: prints the
      offline text).

### 25. Feature ideas (completed 2026-12-05)

- [x] **Turn rules on and off at runtime.** (p2) [feature] (done 2026-12-04 22:57) `notifyd ctl rule NAME on|off|toggle`, as
      dunstctl's rule enable/disable (listed in docs/research.md:53). Silence one noisy source from
      a key binding without editing the config. `Rule.enabled` in rules.py, a SetRule D-Bus method,
      state in state.json, shown in `ctl status`. Size S-M.
- [x] **Scheduled do-not-disturb.** (p2) [feature] (done 2026-12-04 23:02) `schedule: [{mode: dnd, from: '22:00', to: '07:00',
      days: [mon-fri]}]`. Reuses modes, SetModeFor and the bar's `{mode}`. Validation in config.py,
      a minute timer in manager.py. Size S-M.
- [x] **Snooze a notification.** (p3) [feature] (done 2026-12-05 00:05) `ctl snooze ID 10m`, a center key, and an optional
      `snooze-button` rule key: close it and bring it back after the delay, as `ctl pop` does.
      Timers persisted in state.json like a timed pause. Size M.
- [x] **Flood control per app.** (p3) [feature] (done 2026-12-05 00:12) `rate-limit: {count: 5, per: 10s, then: group|skip}`,
      settable in rules: a runaway script collapses into one `xN` card using the existing
      `group-by` mechanism. At intake in manager.py. Size M.
- [x] **Inhibit while a process runs.** (p3) [feature] (done 2026-12-04 23:59) `notifyd ctl inhibit -- CMD` or
      `--while-pid PID`, as swaync's inhibitors: hold notifications exactly as long as a screen
      recording or game runs, through the pause/held-back path. Size M.
- [x] **Pick any notification's action in fzf or rofi.** (p3) [feature] (done 2026-12-04 23:50) `ctl action --pick [ID]`, as
      dunstctl context / makoctl menu; `ctl action` reaches only the default action now. Needs
      actions in `List --json`; follows `history --pick`. Size S.
- [x] **Search the center's history.** (p3) [feature] (done 2026-12-05 00:17) `/` filters cards by text or app as you type,
      Esc clears; j/k through 100+ entries is slow. center.py key handling and card building. Size M.
- [x] **Brightness slider in the center.** (p3) [feature] (done 2026-12-04 23:54) Beside the volume row, as swaync's
      backlight widget, behind `center.brightness: true` when brightnessctl or
      /sys/class/backlight is present. Follows volume.py. Size S.

### 26. Images from phone notifications (completed 2026-12-09)

- [x] **A black monochrome picture vanishes on a dark card.** (p2) [bug] (added 2026-12-09) (done 2026-12-09 19:18) Android's one-color icons, as
      KDE Connect forwards them, are drawn unchanged, so a black one is invisible on the near-black background.
      - Seen with Weather (#2100), Tinder (#2062) and Calendar (#2064) on 2026-12-09: every visible pixel of their
        thumbnails is `rgb(0, 0, 0)`, over `rgba(0, 0, 0, 0.85)`. White ones (Chime) would vanish on a light card.
      - `render/gtk.py`: `load_pixbuf` recolors only theme icons named `*-symbolic`; `image_from_data` never does.
      - Proposed: redraw a picture in the card's text color, keeping its alpha, when it has transparency, its visible
        pixels are all one gray, and that gray has too little contrast with the card. Color and opaque pictures stay
        as they are. Cover the center's thumbnails too, which load as a path (`image-path`).

### 27. Test isolation (completed 2026-12-09)

- [x] **The test suite deletes the user's saved thumbnails.** (p1) [bug] (added 2026-12-09) (done 2026-12-09 19:37) `tests/test_daemon.py`'s bus environment
      sets `XDG_STATE_HOME` and `XDG_CONFIG_HOME` but not `XDG_CACHE_HOME`, so its daemons use the real
      `~/.cache/notifyd/thumbs` and prune every thumbnail their empty history does not name.
      - Seen 2026-12-09 19:16: a full run emptied the directory; center cards and history lost their phone icons.
      - `tools/compare.sh` and `tools/gallery.sh` have the same gap; `tools/with-daemon.sh` sets it.
      - Fix: set `XDG_CACHE_HOME` in all three, and point it at a temporary directory for the whole suite in
        `tests/conftest.py`, so a new test cannot miss it. Test: a thumbnail outside survives a private daemon.

### 28. Review of 0.56-0.63: bugs (completed 2026-12-09)

- [x] **Timed pauses, modes and snoozes run late after a suspend.** (p1) [bug] (added 2026-12-09) (done 2026-12-09 20:13) Each is one long GLib
      timer, and GLib's clock stops while the laptop sleeps: a 22:00-07:00 pause with the lid shut for 8 h ends at 15:00.
      - manager.py `_time_pause`, `_time_mode`, `_park`; `_check_schedule` already avoids it by looking again every minute.
      - Fix: keep the wall-clock end and wake at most a minute ahead, as the schedule does. Read in code, not yet tried.
- [x] **A snoozed card swallows its app's new messages.** (p1) [bug] (added 2026-12-09) (done 2026-12-09 20:13) With `group-by`, `stack-duplicates` or
      `rate-limit`, a new notification joins the snoozed one and stays hidden until it wakes, critical ones too.
      - Reproduced: `group-by: [app]`, snooze for an hour, then a critical one from that app: nothing on screen.
      - `_replace_target` and `_flood_target` (manager.py) should pass over snoozed ids for those three (a `replaces_id` or
        stack tag may still update one), and `_replace` should wake one that turns critical, as it does a held one.
- [x] **Config sections of the wrong type pass `check` and lose every notification.** (p2) [bug] (added 2026-12-09) (done 2026-12-09 20:15) `image: 50`,
      `icon: 25`, `position: top-right`, an empty `position:`, `fade: 100`, `title: 2`, `body: 3`, `style: red` and
      `style: {classes: {accent: red}}` load without a warning, then each popup fails to draw or `Notify` fails.
      - Also in rules. `normalize` (config.py) skips what is not a mapping; it should be a ConfigError.
      - Same family: `center.brightness` is missing from BOOL_KEYS; `group-by: 5` and `timeout: .inf` raise a traceback, not
        a ConfigError; `snooze-default: never` loads but then every plain snooze fails; a timeout over 49 days overflows
        GLib's timer.
- [x] **Misspelled keys inside a section are ignored silently.** (p2) [bug] (added 2026-12-09) (done 2026-12-09 20:15) `position: {anchr: ...}` or
      `center: {hide_on_leave: false}` gets no warning from `notifyd check`: only top-level and rule keys are checked.
      Warn on keys not in DEFAULTS' sections (`style` stays free-form).
- [x] **A process name that is not UTF-8 breaks `Notify` and screen-lock pausing.** (p2) [bug] (added 2026-12-09) (done 2026-12-09 20:13) The kernel cuts
      names at 15 bytes, which can split a character; `process_name` (server.py) and `locker_running` (effects.py) catch only
      OSError. The sender gets a D-Bus error and its popup never shows; any such process stops the `lock.pause` poll.
      - Reproduced both. Fix: decode with `errors='replace'`.
- [x] **Commands started from a popup are killed after 10 minutes.** (p2) [bug] (added 2026-12-09) (done 2026-12-09 20:13) `Runner` (effects.py) kills what
      it started once `communicate(timeout=600)` runs out, so a button, click or `run:` that opens an app (a browser, mpv)
      closes it ten minutes later. Undocumented. Leave it running; stop reading its stderr instead.
- [x] **A critical notification can be replaced by a lesser one.** (p2) [bug] (added 2026-12-09) (done 2026-12-09 20:14) Under `group-by` or a flood card, a
      low-urgency message from the same app takes the critical one's place and its 8 s timeout. `group-by` keeps no
      history entry either.
      - Reproduced. Proposed: grouping never replaces a critical card with one of lower urgency.
- [x] **Notifications open at a crash are lost.** (p2) [bug] (added 2026-12-09) (done 2026-12-09 20:24) Only held and snoozed ones are in state.json; one on
      screen or waiting reaches the history when it closes, so a crash or power cut loses it, critical ones too.
      - Proposed: save the open ones as they arrive and add them to the history (critical: show again) at the next start.
- [x] **A pause by hand during `ctl inhibit` ends after a restart.** (p3) [bug] (added 2026-12-09) (done 2026-12-09 20:32) `pause()` clears
      `inhibit_paused` but returns before `_save_state` when already paused, so the restarted daemon resumes after 10 s.
- [x] **Held-back notifications are collapsed by `rate-limit` at a restart.** (p3) [bug] (added 2026-12-09) (done 2026-12-09 20:32) Restoring sends them all
      through `notify` at once: six held a minute apart came back as three. Skip the limit for restored and popped ones.
- [x] **A rule's rewrite is applied twice to restored notifications.** (p3) [bug] (added 2026-12-09) (done 2026-12-09 20:32) A held, snoozed or
      crash-restored one is saved as rewritten, then goes through the rules again: `'{summary} (on {app})'` gives
      "x (on a) (on a)". Reproduced. Save the text as it was sent (`n.sent`), unless a filter changed it.
- [x] **Notification ids start over after clearing the history and restarting.** (p3) [bug] (added 2026-12-09) (done 2026-12-09 20:32) `next_id` comes from
      the history alone, so a script's saved id (`--replace-name`, `-r`) can replace another app's popup. Keep it in state.json.
- [x] **`ctl history -n -1` gives a traceback.** (p3) [bug] (added 2026-12-09) (done 2026-12-09 20:32) `-n` takes any integer (cli.py); reject negatives
      with exit 2, as ids do.
- [x] **The center's group × and Clear reach more or less than they show.** (p3) [bug] (added 2026-12-09) (done 2026-12-09 20:32) By app, × and the count
      cover only the entries loaded so far (`center.cards`); during a search, Clear and `C` still wipe everything.
- [x] **`ctl bar` misses snoozes and inhibitors.** (p3) [bug] (added 2026-12-09) (done 2026-12-09 20:32) BAR_EVENTS lacks `snoozed`, so `{shown}` is stale
      until the next event; there is no field for either.

### 29. Features and suggestions (completed 2026-12-09)

- [x] **Tell when the running daemon is older than the code.** (p2) [feature] (added 2026-12-09) (done 2026-12-09 20:40) After an update without a restart,
      `ctl status` should say "daemon 0.63.1, installed 0.63.2"; a new `ctl` command fails with a bare D-Bus error today.
- [x] **End a snooze early.** (p3) [feature] (added 2026-12-09) (done 2026-12-09 20:40) `ctl unsnooze [ID]`, and `z` on a snoozed card in the center; now it
      can only be snoozed again or closed. The card's "until" also needs a date past 24 hours.
- [x] **Explain why a notification looks as it does.** (p3) [feature] (added 2026-12-09) (done 2026-12-09 20:40) `notifyd rules --id ID` for one from the
      history, flags for the match fields it lacks (mode, process, category, icon, stack tag), and rules turned off with
      `ctl rule` taken into account.
- [x] **Undo for Clear and forget.** (p3) [feature] (added 2026-12-09) (done 2026-12-09 20:40) One `C` wipes the history and its thumbnails at once, with no
      way back. Keep the last cleared set until the next clear: `u` in the center, `ctl forget --undo`.
- [x] **Sharper pictures in the center and history.** (p3) [feature] (added 2026-12-09) (done 2026-12-09 20:40) Thumbnails are saved at 64 px but drawn at
      `image.size` (75, doubled on HiDPI), and small picture files are scaled up while image data is not. Save at the drawn
      size and never enlarge.

### 30. Tests, startup and upkeep (completed 2026-12-09)

- [x] **Run the tests on GitHub.** (p2) [test] (added 2026-12-09) (done 2026-12-09 20:46) There is no CI: a workflow running ruff and pytest (Xvfb,
      dbus, PyGObject) on push would also catch what depends on this desktop's environment, as the deleted thumbnails did.
- [x] **The test suite takes 2.5 to 5 minutes.** (p3) [perf] (added 2026-12-09) (done 2026-12-09 21:35) It runs one test at a time and most
      start several `notifyd` processes (0.5 to 1 s each on a busy laptop). 0.66.0 asks for readiness over D-Bus; still
      4:23 under load 14. Next: pytest-xdist (displays and buses are private now), and fewer `notifyd ctl` runs.
- [x] **Test displays are picked by process id.** (p3) [test] (added 2026-12-09) (done 2026-12-09 20:46) Six places use `:60-:98` from `os.getpid() % 9`
      and `wait_for_xvfb` accepts a stale socket, so two runs (or one after a crash) can collide. Use `Xvfb -displayfd`.
- [x] **notifyd fails twice at login before X is ready.** (p3) [bug] (added 2026-12-09) (done 2026-12-09 20:40) The unit started at 19:22:08 with no DISPLAY,
      failed, and came up at 19:22:15 on its third try; popups sent before that are lost. Find what starts it early, or
      wait for the display instead of exiting.
- [x] **History entries keep naming deleted thumbnails.** (p3) [chore] (added 2026-12-09) (done 2026-12-09 20:32) 76 point at files the test suite removed;
      each logs a warning when the center draws it. Drop the key at load when its file is gone.
- [x] **`ctl inhibit` uses a deprecated GLib call.** (p3) [chore] (added 2026-12-09) (done 2026-12-09 20:32) `GLib.unix_signal_add` (cli.py); daemon.py
      already picks `GLibUnix.signal_add` when it is there.

### 31. Sizes, positions, hiding and the test-progress popup (completed 2026-12-11)

- [x] **Width and height for one notification.** (p2) [feature] (added 2026-12-11) (done 2026-12-11 10:02) `notifyd-send --width` and
      `--height`, and a `height` config key; rules can set both.
- [x] **Maximum width and height.** (p2) [feature] (added 2026-12-11) (done 2026-12-11 10:02) `--max-width` and `--max-height` (`max-width`,
      `max-height`): the popup fits its content up to that; text past it is cut with an ellipsis.
- [x] **Position for one notification.** (p2) [feature] (added 2026-12-11) (done 2026-12-11 10:02) `--position`: an anchor, or pixels `X,Y`
      (negative from the right or bottom); new anchors `center`, `center-left`, `center-right`.
- [x] **Hide a notification through its updates.** (p2) [feature] (added 2026-12-11) (done 2026-12-11 10:02) `ctl hide` and `unhide` by id or
      `--app`: replaced and updated ones stay hidden, one that turns critical comes back. An app stays hidden for new
      ones too, across restarts, until unhidden; `ctl status` lists it.
- [x] **Click to hide.** (p2) [feature] (added 2026-12-11) (done 2026-12-11 10:02) `--click-hide`, or `click: {left: hide}` in a rule.
- [x] **Unhide in the notification center.** (p2) [feature] (added 2026-12-11) (done 2026-12-11 10:02) An Unhide button on hidden cards and one
      for each hidden app, and a key.
- [x] **A nicer test-progress notification.** (p2) [feature] (added 2026-12-11) (done 2026-12-11 10:40) In `~/.shell` (test-progress's
      `notify.py`), after notifyd has the above: no app name or time, the time left as `-1:15` right-aligned on the
      file's line (`--body-end`), clearer colors, a click hides it.

### 32. Security and privacy (completed 2026-12-11)

- [x] **A link past the body's cap opens anything.** (p1) [bug] (added 2026-12-11) (done 2026-12-11 10:45) `GtkRenderer.label` connects
      `activate-link` only when the text it starts with has a link. When `max-lines` (or a height) cuts the link off,
      hovering shows it in a label without the handler: a click lets GTK open any scheme (`file:`, ...) past
      `safe_link`, and an `action:` link does nothing. `limit_height` and `expand` should go through
      `split_action_links` and always connect.
- [x] **Escape sequences in a notification reach the terminal.** (p1) [bug] (added 2026-12-11) (done 2026-12-11 10:45) The log, `ctl watch`,
      `ctl list`, `ctl history` and the fzf pickers print app, summary and body with their control characters: a
      sender can set the terminal's title, clear it or write to the clipboard (OSC 52). Strip C0, DEL and C1 in
      `log.one_line` and for the app name.
- [x] **Notifications come out on a locked screen.** (p1) [bug] (added 2026-12-11) (done 2026-12-11 10:45) With `lock.pause`, one waiting for
      room is shown when another closes, one delayed for fullscreen is shown when that ends (`_check_fullscreen` asks
      only about pause), an update redraws one on screen, and those on screen when it locks stay. `_place` and
      `_fill_waiting` should ask about the lock, and locking should park what is shown.
- [x] **`history.size: 0` still writes to disk.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 10:45) `History.append` adds the entry to
      `history.jsonl` although it keeps none, and the next start reads none of it. Write nothing, and empty the file.
- [x] **A huge body freezes the daemon.** (p2) [perf] (added 2026-12-11) (done 2026-12-11 10:45) Measured for one notification: 100 KB of `<`
      15 s, 20 000 `<a` 8 s, 1 MB of plain text 2.6 s, 3000 lines with `max-lines: 0` 2.8 s. Cap the summary and body
      (about 1 KB and 16 KB) before the markup passes and log the cut; the tag patterns are quadratic on unclosed
      tags.

### 33. Bugs (completed 2026-12-11)

- [x] **A rule's regex group named like a field loses the notification.** (p1) [bug] (added 2026-12-11) (done 2026-12-11 10:45) `match:
      {summary: '/(?P<app>.*)/'}` with any rewrite raises TypeError in `_apply_rewrite` (also `summary`, `body`,
      `category`, `urgency`): `Notify` answers with an error and nothing shows. Let the group win, or refuse the name
      in `notifyd check`.
- [x] **Rewrites apply again in the center and on `pop`.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 11:07) History keeps the rewritten
      text, and the rules run on that: `'{summary} (on {app})'` becomes `s (on a) (on a)`. Keep the text as sent in
      the entry, or leave rewrites out when showing an entry again.
- [x] **A bad style value empties every popup's style when the center opens.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 11:07)
      `Center.scope` puts its CSS in the shared provider without `checked_css`: after `style: {background: nonsense}`,
      opening the center turned an open popup transparent.
- [x] **Do not disturb lets waiting ones through.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 11:07) Pausing with more than `max-visible`
      open: each time one closes, a waiting one is shown. `resume` also ignores `fullscreen: delay`.
- [x] **`pop` can seem to do nothing.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 11:07) It prints an id, but while paused the
      notification is held back, and for a hidden app it stays hidden. One asked for by hand should show.
- [x] **A filter's `urgency` and `hints` change little.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 11:07) A filter that makes one
      critical leaves the normal timeout, and its `x-notifyd-*` and color hints do nothing: the settings were resolved
      before. Work them out again (without matching the rules again).
- [x] **A long title end or body end widens the popup.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 11:07) 120 characters in
      `x-notifyd-title-end` or `x-notifyd-body-end` made a 350 px popup over 1100 px wide. Cap them to a part of the
      width, with an ellipsis.
- [x] **A filter that prints a lone surrogate loses the notification.** (p3) [bug] (added 2026-12-11) (done 2026-12-11 11:07) `{"summary":
      "\ud800"}` is valid JSON but not UTF-8: sending the event raises UnicodeEncodeError in `_admit`. Clean the text
      in `apply_filter`.
- [x] **Bad `body-end` markup is not flagged.** (p3) [bug] (added 2026-12-11) (done 2026-12-11 11:07) Only the summary and body are checked;
      check both end hints, with the warning and the mark.
- [x] **`body_end` is missing from history.** (p3) [bug] (added 2026-12-11) (done 2026-12-11 11:07) `summary_dict` stores `title_end` only, so
      a center card or a `pop` loses it.
- [x] **Enter on a hidden card does nothing.** (p3) [bug] (added 2026-12-11) (done 2026-12-11 11:07) With `click: {left: hide}` the center's
      Enter hides an open card, and on one already hidden it has no effect. Enter should unhide.
- [x] **The center closes while a reply is typed.** (p3) [bug] (added 2026-12-11) (done 2026-12-11 11:07) With `hide-on-leave`, moving the
      pointer off the center closes it while a reply or a search is being typed.
- [x] **A presets directory made later is not watched.** (p3) [bug] (added 2026-12-11) (done 2026-12-11 11:07) `watch_config` looks once at
      start: the first user preset needs a restart to follow edits.
- [x] **`height` beats `max-height`.** (p3) [bug] (added 2026-12-11) (done 2026-12-11 11:07) Both set in one place (`height: 300`,
      `max-height: 120`) gives 300; and a height above the monitor's is not clamped.

### 34. Features (completed 2026-12-11)

- [x] **Hide an app from its popup or card.** (p2) [feature] (added 2026-12-11) (done 2026-12-11 11:16) Hiding an app needs `ctl hide --app`.
      Add "Hide this app" to the center's card (and a click value `hide-app`).
- [x] **Hide for a while.** (p2) [feature] (added 2026-12-11) (done 2026-12-11 11:16) `ctl hide --app X --for 1h` (and by id), as pause and
      mode have.
- [x] **Hidden ones in the status bar.** (p2) [feature] (added 2026-12-11) (done 2026-12-11 11:16) A `{hidden}` field for `ctl bar`: an app
      hidden across restarts is otherwise easy to forget. `ctl list --hidden` too.
- [x] **Search the history from the command line.** (p2) [feature] (added 2026-12-11) (done 2026-12-11 11:16) `ctl history --app X --grep TEXT
      --since 2h` (matching as `ctl close` does).
- [x] **`notifyd rules` shows every setting a rule can change.** (p2) [feature] (added 2026-12-11) (done 2026-12-11 11:16) It leaves out
      position, height, max-width, max-height, click, sound, timeout-bar and filter; `--hint x-notifyd-width=500` is
      text, so it is ignored. Print what differs from the config, and read numbers.
- [x] **`notifyd check` tries the styles.** (p3) [feature] (added 2026-12-11) (done 2026-12-11 11:39) Run the config's, the rules' and the
      preset's CSS through GTK's parser: a bad color shows only when a popup is drawn.
- [x] **Counts per app.** (p3) [feature] (added 2026-12-11) (done 2026-12-11 11:39) `ctl stats`: how many per app and rule, shown, expired
      unclicked and suppressed, over the history: says what to write a rule for.
- [x] **`notifyd-send -i ./icon.png` works.** (p3) [feature] (added 2026-12-11) (done 2026-12-11 11:39) The daemon refuses relative paths;
      resolve them in the sender, as `--image` does.

### 35. Upkeep (completed 2026-12-11)

- [x] **README and examples for 0.67.0.** (p2) [docs] (added 2026-12-11) (done 2026-12-11 11:39) Neither mentions hiding, sizes, or positions
      per notification; add them to the README, `examples/demo.yaml` and `docs/design.md`.
- [x] **Split `manager.py`.** (p3) [refactor] (added 2026-12-11) (done 2026-12-11 11:47) 1600 lines: move the saved state, the timed
      pause/mode/schedule, and snooze/hide into modules of their own. The lock and pause bugs above come from each
      path asking for itself whether one may show; make that one function first.
- [x] **Prune `arrivals`.** (p3) [perf] (added 2026-12-11) (done 2026-12-11 11:39) `rate-limit` keeps an entry for every app name ever seen; a
      sender that makes up names grows it without end.
- [x] **Fuzz the sender's side.** (p3) [test] (added 2026-12-11) (done 2026-12-11 11:39) Feed random markup, hints, actions and filter output
      through `Server.dispatch` to a drawn popup: no exception, under 200 ms each. It would have found six of the
      items above.
- [x] **Add a LICENSE.** (p3) [chore] (added 2026-12-11) (done 2026-12-11 11:44) The repository is public and has none.

### 36. Robustness (completed 2026-12-11)

- [x] **A message can freeze the daemon.** (p1) [bug] (added 2026-12-11) (done 2026-12-11 12:18) `one_time_code` takes time quadratic in a run of
      spaces after a word such as "code": a body of 16,000 of them took `notify()` 32 s. `copy-code` is on by
      default, so any chat message reaches it. Collapse whitespace first and bound the `\s*` runs; many "zip code
      90210" take 0.8 s, since each match searches the text from its start again. Add both to the fuzz test.
- [x] **Restarting notifyd kills what it started.** (p1) [bug] (added 2026-12-11) (done 2026-12-11 12:18) The unit's `KillMode` is the default
      `control-group`, so a browser opened by a link or a program from `run:`, a button or `click: exec:` dies with a
      `systemctl --user restart` (their own session does not help). `KillMode=process`, or start them in a scope.
- [x] **A huge picture file is decoded whole.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 12:18) `MAX_IMAGE_SIDE` guards image-data only: a 17 KB
      PNG of 12000x12000 as `image-path` takes 1.3 s and 670 MB. Check `get_file_info` before loading, for cover art too.
- [x] **A bad date in the config is a traceback.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 12:18) `x: 2026-13-45` makes PyYAML raise ValueError,
      which `load_config` and `load_preset` let through: `check` and the daemon's start crash, and a reload raises
      instead of keeping the old config.
- [x] **An empty `gap:` or `margin-right:` breaks drawing.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 12:18) `position: {gap: }` passes `check`,
      then no popup is drawn; `image: {margin-right: }` fails the same way for those with a picture. So do `.inf`
      for `position.margin` and `line-spacing`. Reject them in the config, as `position.margin: ` is.
- [x] **A failing log stream loses notifications.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 12:18) `EventLog.emit` catches a broken pipe but no
      other OSError: with stderr on a full disk or a terminal that is gone, the error goes up through `notify()`.
- [x] **One damaged history entry breaks the center.** (p3) [bug] (added 2026-12-11) (done 2026-12-11 12:18) `valid_entry` does not look at `received`,
      `sender` or `duplicates`; a line with a wrong type in one makes every opening of the center fail.
- [x] **Cover art that fails is fetched again and again.** (p3) [bug] (added 2026-12-11) (done 2026-12-11 12:18) Each rebuild of the center starts a
      thread and a request for it; remember failures for a while. A malformed URL is also a traceback in the log
      (`InvalidURL` and `ValueError` are not caught).
- [x] **`log.file` cannot be rotated.** (p3) [bug] (added 2026-12-11) (done 2026-12-11 12:18) It is reopened only when its path changes, so after a
      rename lines go on into the old file. Reopen on reload.

### 37. The center and clicks (completed 2026-12-11)

- [x] **The list jumps while it is being read.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 12:18) Any event rebuilds the panel, and the new list
      scrolls to the selected card: scroll down with the wheel, and the next notification or progress update throws
      it back to the top. Keep the scroll position unless the selection moved.
- [x] **Super+key acts on a card.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 12:18) `on_key` leaves out Ctrl and Alt but not Super: with the
      keyboard grabbed, a WM binding such as Super+d forgets the selected card, and Super+Shift+c clears everything.
- [x] **`default-action` can press notifyd's own button.** (p2) [bug] (added 2026-12-11) (done 2026-12-11 12:18) A right click (and `ctl action ID`)
      without a default action takes the first one: on a message with a code and `snooze-buttons` it snoozes it.
      Use the rule `ctl action` without an id has (`default_target`).
- [x] **Hiding the center during a slider drag stops its updates.** (p3) [bug] (added 2026-12-11) (done 2026-12-11 12:18) `dragging` stays set, as the
      release never comes, so nothing is rebuilt while it is open again. Reset it in `hide()`.
- [x] **Any button on a history card shows it again.** (p3) [feature] (added 2026-12-11) (done 2026-12-11 12:18) Right and middle click do what left does.
      Let middle forget it, and right do nothing or show its details (`i`).
- [x] **The center's clock and volume stand still.** (p3) [feature] (added 2026-12-11) (done 2026-12-11 12:18) Both are read when it opens; left open
      (`hide-on-leave: false`) they go stale. Tick the clock each minute, and read the volume again now and then.

### 38. Command line (completed 2026-12-11)

- [x] **`notifyd-send` with bytes that are not UTF-8 is a traceback.** (p3) [bug] (added 2026-12-11) (done 2026-12-11 12:18) Scripts pass file names:
      `notifyd-send $'a\xff'` raises UnicodeEncodeError and sends nothing. Replace the bytes.
- [x] **One broken preset breaks `notifyd presets`.** (p3) [bug] (added 2026-12-11) (done 2026-12-11 12:18) A user preset with a YAML error is a traceback
      instead of the list. Print the error beside its name.
- [x] **Days in durations.** (p3) [feature] (added 2026-12-11) (done 2026-12-11 12:18) `7d` is not understood, though limits are told in days. Add `d`
      (and `w`). `--since` also refuses more than 30 days, and `ctl stats --since` names `history --since` in its errors.
- [x] **Say that at most 12 buttons are drawn.** (p3) [docs] (added 2026-12-11) (done 2026-12-11 12:18) Neither `docs/config.md` nor the man page has that,
      or that long labels are cut.

### 39. Docs, help, completions and the demo (completed 2026-12-11)

- [x] **The demo shows the features since 0.55.** (p2) [docs] (added 2026-12-11) (done 2026-12-11 14:06) Snooze, do not disturb (pause
      --for, inhibit), flood control (rate-limit), the history tools (history --grep, stats, pop, forget --undo),
      ctl rule on/off, the Copy button for codes and --body-end are not in `just demo`.
- [x] **Completions for apps, modes, history ids and durations.** (p2) [feature] (added 2026-12-11) (done 2026-12-11 14:06) `--app`,
      `ctl mode`, `rules --mode`, `ctl pop`/`forget`, `rules --id`, `--for`/`--since`, `--position` and
      `--hide-parts` complete nothing.
- [x] **The man page and --help catch up.** (p3) [docs] (added 2026-12-11) (done 2026-12-11 14:06) What `check` checks, days and weeks in
      durations, the unit file and thumbnail cache under FILES, newer examples.

### 40. Help format (completed 2026-12-12)

- [x] **Help in help-format v1.** (p2) [feature] (added 2026-12-12) (done 2026-12-12 00:37) `notifyd`, every `notifyd SUB`
      and `notifyd ctl SUB`, and `notifyd-send` print their help in the layout fzf-tab's previews
      read (line 1 `NAME SUB - summary`, Usage, Description, Commands, Arguments, Switches,
      Examples, See also; width and color by the environment), from one spec that also writes the
      man pages, the README's command list and the zsh and bash completions; tests time every help
      and fail when a generated file is out of date.

### 41. Completion data (completed 2026-12-12)

- [x] **Completion data, the help-format v1 addendum.** (p2) [feature] (added 2026-12-12) (done 2026-12-12 05:55) The
  "Completion data" rule now in `~/.claude/CLAUDE.md`'s --help format (settled with the fzf-tab
  session on 2026-12-12; fzf-tab's list and preview show it):
  - Every item `notifyd`'s zsh completion offers has a description and something to preview:
    subcommands their line-1 summary and their help, switches their Switches entry, and literal
    values (fields, tags, modes, names from the tool's data) a one-line summary in the list and a
    page of their own, `notifyd help TOPIC`: help-format v1 (line 1 `notifyd TOPIC - summary`, Usage,
    Description, Examples), fast and side-effect free, an unknown topic exits non-zero.
  - The data lives in the same spec as the help, man page and completions; a test fails when an
    item lacks its summary or its page.
  - Subcommands and switches in separate completion groups (zsh tags), never one mixed group.
  - Where `notifyd` has fields: the forms exact and the same everywhere, `FIELD:VALUE` filters
    (`~FIELD:VALUE` excludes), `FIELD=VALUE`, `FIELD=+VALUE` and `FIELD=-VALUE` assign.
  - Every Examples entry a whole command starting with `notifyd`, copyable as typed (quoted values
    quoted), its explanation line under it at indent 6: fzf-tab's examples group (shell 0.232.0)
    offers them as completions filtered by the words typed, the explanation as the description.
  `notifyd-send` too.
