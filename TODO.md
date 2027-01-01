# TODO

notifyd: one notification daemon for this desktop that combines deadd's look and notification
center with dunst's rules, stacking and CLI, plus preset styles, a notify-send replacement and
colorful logging. Research is in `docs/research.md`, the design in `docs/design.md`, the config
reference in `docs/config.md`. Every item has a priority, `(p1)` high, `(p2)` normal or `(p3)` low,
and a category: bug, feature, refactor, docs, test, chore or perf. Decisions taken on 2026-11-10
(Python + GTK3, YAML, Pango plus preset-named styles, rules override sender timeouts, notification
center after popups + history) are under Completed.

Reviewed: 2026-12-31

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

- [x] **Every notification's D-Bus message stays in memory: 67 KB for each 128x128 picture.** (p1) [bug] (added 2026-12-31) (done 2026-12-31 16:17) PyGObject's `register_object` never frees the call; `register_object_with_closures2` does
      Measured: RSS grows 10 MB per 150 pictures without end, also with no renderer, no history and a rule
      that skips them; text-only messages leak too little to see. A bare server with 1100 pictures: 30 to
      102 MB, and 30 to 31 MB with `register_object_with_closures2` (GLib 2.84 and later; here 2.88). Fix:
      use it in `Server.__init__` (`server.py`) when `Gio.DBusConnection` has it, else the old call. A
      test_daemon case: a few hundred pictures, RSS growth under a limit.
- [x] **Each text label is measured about 6 times slower than it need be.** (p2) [perf] (added 2026-12-31) (done 2026-12-31 16:17) `set_max_width_chars(1)` makes GTK lay the text out one character wide on every measurement
      `GtkRenderer.label` (`render/gtk.py`). The claude-tasks card (13 lines) takes 8.2 ms per measurement,
      1.4 ms with `set_width_chars(10)` added, at the same height; it is measured several times per update,
      45-55 ms of CPU in all, and the live daemon averages 4-5% of a core on it. The smallest width becomes
      about 80 px: check narrow columns beside large pictures, `max-width` (`size()` finds these labels by
      `get_max_width_chars() == 1`) and the center's cards.
- [x] **An animated progress bar wakes the daemon at the screen's full refresh rate.** (p3) [perf] (added 2026-12-31) (done 2026-12-31 16:17) 84 wakeups/s and 1.6% of a core for one shimmer bar, for 30 redraws/s
      `StyledProgressBar` uses `add_tick_callback`, which keeps GTK's frame clock running; `FRAME_MS` only
      skips the redraw. Fix: `GLib.timeout_add(FRAME_MS, ...)`, started on map and stopped on unmap.
- [x] **The timeout bar ticks 10 times a second however slowly it moves.** (p3) [perf] (added 2026-12-31) (done 2026-12-31 16:17) a one-hour bar moves a pixel every 10 s but redraws 10 times a second
      `TIMEOUT_BAR_TICK` (`render/gtk.py`): 20 wakeups/s per popup, also while hovered (stopped). Fix: an
      interval of timeout / width in px, at least 100 ms, none while hovered, and no redraw unless the
      drawn pixel changes.
      Done (0.76.3): one tick per pixel, 100 ms to 5 s apart; a hovered bar still ticks, but draws nothing.
- [x] **A card updated every second or two rewrites open.json each time.** (p3) [perf] (added 2026-12-31) (done 2026-12-31 16:17) tens of thousands of small writes a day from a live task card
      `_open_changed` (`manager.py`) waits `OPEN_SAVE_MS` (100 ms), good for bursts only. Fix: save soon when
      something opens or closes, and at most every 10 s or so for a replacement (critical ones at once).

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

- [x] **Mark what is new in the center since it was last opened.** (p3) [feature] (added 2026-12-31) (done 2026-12-31 16:28) missed ones are counted for the bar, but look like the rest in the center
      xfce4-notifyd keeps `is_read` per entry; swaync #214 asks for it. `Manager.seen()` already runs at each
      opening: keep its time, give newer history cards a class (`.unread`, a style key) until it closes.
- [x] **Sliders that run commands, for monitors without a backlight.** (p3) [feature] (added 2026-12-31) (done 2026-12-31 16:34) the center's brightness row needs `brightnessctl`, which finds nothing on a desktop
      swaync has a generic `slider` widget (and #697 for ddcutil). `center.sliders: [{label, get, set, min,
      max}]`, with `get` printing a number and `set` given `NOTIFYD_VALUE`, covers `ddcutil setvcp 10`.
      ddcutil is slow: send only the last value of a drag, one command at a time.
- [x] **A seek bar and a choice of player in the now-playing row.** (p3) [feature] (added 2026-12-31) (done 2026-12-31 16:34) `mpris.pick` shows one player, the first by name of those playing
      swaync #752, #744, #459. Next/previous player when several have a title, the last one that changed
      first; position from `Position` when the center opens, then the clock, `SetPosition` on a drag.
- [x] **Group the center by something other than the app.** (p3) [feature] (added 2026-12-31) (done 2026-12-31 16:32) all of a browser's sites land in one group
      swaync #392. `center.group-by: [app, category]`, or a rule key `group: '{site}'` (a template, as the
      rewrites are) that the By app view uses in place of the app.
- [x] **A setting for how times are written.** (p3) [feature] (added 2026-12-31) (done 2026-12-31 16:30) `%H:%M` is fixed in popups and in the center
      `render/gtk.py` build_card and `render/center.py`. A `time-format` key (strftime), and `relative` for
      "5 min ago" in the center (xfce4-notifyd `date-time-format`, swaync #760, dunst `show_age_threshold`).
- [x] **Show a notification on every monitor.** (p3) [feature] (added 2026-12-31) (done 2026-12-31 16:37) the most asked-for thing in dunst (#45) and mako (#200)
      `position.monitor: all`: one window per monitor for a notification. `windows` holds one per id today,
      so this is a larger change; an alternative is copies on demand for critical ones only.

## notifyd-send

- [x] **`notifyd-send -i` should also send the image-path hint, as notify-send 0.8 does.** (p3) [bug] (added 2026-12-30) (done 2026-12-30 02:23) A script moved from notify-send to notifyd-send loses its picture
      notify-send 0.8.8 sends `-i ICON` as app_icon and as the image-path hint (powerd's dialog-warning
      shows as the card's picture that way). `notifyd-send -i` sets only app_icon (`send.py` --icon),
      which notifyd draws in the header, so a rule hiding app-icon leaves no icon at all. Send
      image-path too when `--image` is not given, as notify-send does; note it in the help.

- [x] **Unnamed actions count from 0; notify-send counts from 1 since 0.8.9.** (p2) [bug] (added 2026-12-31) (done 2026-12-31 16:45) `-A Yes -A No` prints 0 or 1 here, 1 or 2 there
      libnotify 97c8122 made it match its own documentation. `parse_actions` (`send.py`) uses the index: start
      at 1, note it in the changelog as a change and check the scripts in ~/.shell that read the number.
- [x] **notify-send flags notifyd-send lacks.** (p3) [feature] (added 2026-12-31) (done 2026-12-31 16:45) `-n, --app-icon`, `--id-fd`, `--selected-action-fd`, `--activation-token-fd`
      In libnotify 0.8.9's `tools/notify-send.c`. The fd flags write the id, the action and the token apart
      from each other, so a script need not parse stdout; take only descriptors above 0, as it does.

## Importers

- [x] **`notifyd import dunst` writes configs that `notifyd check` rejects, and crashes on non-UTF-8 files.** (p3) [bug] (added 2026-12-30) (done 2026-12-30 02:14) Values are copied without checking; a bad file ends in a traceback
      `timeout = abc` under `[urgency_low]` imports with exit 0; `notifyd check` then fails ("expected a
      duration"): `_dunst_duration` (`importer.py:294-300`) returns non-numeric values unchanged. A
      non-UTF-8 deadd.yml or dunstrc raises UnicodeDecodeError: `import_command`'s `read()` catches
      only OSError, and its `css.read_text()` has no handler. Fix: run `load_config(text=...)` on the
      result before printing or writing (a `note:` and drop the key, or refuse with `-o`), catch
      UnicodeDecodeError as "not UTF-8 text" as `check` does; tests for both.

## Rules and config

- [x] **What a filter prints does not count for replacing or stacking.** (p2) [bug] (added 2026-12-31) (done 2026-12-31 16:46) two notifications a filter gives the same stack tag, or the same text, both stay on screen
      Checked: `notify()` picks the target before the filter runs and `_filtered` keeps it. dunst has the same
      with scripts (#1047). Fix: with no target yet, ask `_replace_target` again in `_filtered` (without
      counting it for `rate-limit` twice) and take over that id's place; the sender already has its own id,
      so close the older one instead of reusing its id. Say so in `docs/config.md`.
- [x] **A mode only affects notifications that arrive later.** (p3) [feature] (added 2026-12-31) (done 2026-12-31 16:47) `ctl mode focus` leaves popups on screen that focus skips
      Checked with a rule `match: {mode: focus}, skip: true`; mako #497. `set_rule` already gives open ones
      their new look. On a switch, resolve them again and hide those now skipped (still open, back when the
      mode ends); their timers stay.
- [x] **`match` cannot say "not".** (p3) [feature] (added 2026-12-31) (done 2026-12-31 16:48) all apps but one needs a regex such as `/^(?!discord$)/`
      dunst added negative matches (#1384, #1536). `match: {not: {app: discord}}`, with the same fields and
      lists, refused when empty; until then show the regex form in `docs/config.md`.
- [x] **Include other config files.** (p3) [feature] (added 2026-12-31) (done 2026-12-31 16:49) one shared config with a part per machine (laptop and desktop)
      mako and fnott 1.9 have `include`; dunst #796, swaync #607. `include: [rules.yaml, ~/x.yaml]`: relative to
      the file, read first, the including file on top, `rules` lists joined; loops refused, a missing file a
      warning; `check` names the file of each error, and the reload watch follows them all.
- [x] **A timeout that depends on how much there is to read.** (p3) [feature] (added 2026-12-31) (done 2026-12-31 16:50) 8 s is long for "Volume 60%" and short for a paragraph
      runst estimates the reading time (`auto_clear`). `timeout: auto` (also in a rule): about 3 s plus 60 ms per
      character of plain text, between 4 and 30 s.
- [x] **A list in the `hlcolor` hint is ignored.** (p3) [feature] (added 2026-12-31) (done 2026-12-31 16:51) dunst draws a gradient from a string array
      `hint_style` (`rules.py`) passes it to `css_color`, which takes only text. With two or more valid colors
      set `progress.colors` and `fill: gradient`; cap the count.

## Tests, docs and CI

- [x] **The demo's do-not-disturb test fails now and then on a busy machine.** (p3) [test] (added 2026-12-31) (done 2026-12-31 16:51) `ctl inhibit` holds for one second there, and two commands have to finish within it
      `tests/test_demo.py::test_the_tour_snoozes_holds_back_and_reads_the_history` failed once in a parallel
      run at load 22 and passed alone. `tools/demo.sh` `dnd` runs `ctl inhibit -- sleep 1` with `--fast`, then
      `notifyd-send` and `ctl bar`. Fix: inhibit on a command that ends when the demo says so (reading a fifo)
      instead of a fixed second.

## D-Bus and the spec

- [x] **Two open notifications can end up with the same stack tag.** (p3) [bug] (added 2026-12-31) (done 2026-12-31 16:53) replacing #1 with the tag that #2 has leaves both
      Checked in `_replace_target`: `replaces_id` wins and the tag is not looked at again, so later updates by tag
      go to whichever is first. mako crashed on this combination (#653). Fix: `replaces_id` still wins, and
      another open one of the same app and tag is closed (reason 3).
- [x] **An inline reply's text goes to every program on the session bus.** (p3) [bug] (added 2026-12-31) (done 2026-12-31 16:53) `NotificationReplied` is broadcast
      `Server.emit_reply` emits with no destination. Send it to the bus name that sent the notification (keep
      the sender's unique name in `n.sender`), and broadcast only when that name is gone. `ActionInvoked` has
      to stay a broadcast: `notifyd-send --listen` waits in another process.
- [x] **Activation tokens carry no time, and the spec version is 1.2.** (p3) [feature] (added 2026-12-31) (done 2026-12-31 16:54) an app may not be allowed to raise its window after a click
      `emit_action` (`server.py`) ends the token in `_TIME0`. Pass the click's event time from the renderer
      (`_TIME<ms>`; keys and `ctl` have none), or let `GdkAppLaunchContext` make it, as xfce4-notifyd does
      (37de512). It, swaync and mate report spec 1.3: read what 1.3 adds before saying so too.

## History and restoring

- [x] **A notification hidden by hand is shown again after a restart.** (p3) [bug] (added 2027-01-01) (done 2027-01-01 04:21) `ctl hide ID` puts
      it in `hidden`, which the state file does not keep (only `hidden_apps` and `hidden_until`, `state.py:206`), so the
      next daemon shows it. Keep which open ones are hidden, and until when, with them.

- [x] **A notification restored from the history loses its buttons, progress bar and layout hints.** (p3) [feature] (added 2026-12-30) (done 2026-12-31 16:55) `ctl pop` and the center bring back text, picture and tag only
      `Manager.entry_hints` (`manager.py`) knows urgency, category, stack tag, the ends and the picture; the
      `value` hint and the `x-notifyd-*` size, place and wrap hints are not in `summary_dict`, so a restored
      card can look different. Actions are dropped since the sender has already heard NotificationClosed.
      Fix: keep the plain layout hints and `value` in the entry; buttons only for rule commands (as now).
- [x] **`ctl unhide` and `pop --persistent` of a hidden one show nothing while paused.** (p3) [bug] (added 2026-12-30) (done 2026-12-31 17:01) it goes to the held-back queue, though a popped one shows
      `ParkedMixin.unhide` calls `_hold_or_place`, whose `why_held` only lets critical ones and `n.again`
      through a pause. Asked for by hand, it should show as `pop` does (not over the lock).

- [x] **Keep a notification open in the center after its popup times out.** (p2) [feature] (added 2026-12-31) (done 2026-12-31 16:27) once it expires its buttons, reply field and links are dead
      The sender hears `NotificationClosed` at once, so nothing can be done with a missed message later;
      dunst #1065 and mako #616 ask for this, and swaync keeps them live. `on-expire: hide` (also in a rule;
      `close` by default) would take the popup off through `ParkedMixin` with no signal until it is dismissed.
      Decide: a limit (count or age, then a real close), whether it counts as missed, and `notify-send -w`,
      which would wait on. It also covers much of the restored-buttons item above.

- [x] **`ctl action --or-close` ($mod+grave) presses Stop on a running task's card.** (p1) [bug] (added 2026-12-30) (done 2026-12-30 13:41) a card whose only action is destructive counts as having a default one
      `Manager.default_target` (`manager.py`) takes a lone action as the default, and the claude-tasks cards
      send just `stop`, so the key meant to open or dismiss ends the task. Fix: with `--or-close`, only an
      action keyed `default` counts and any other card that stays is dismissed; or claude-tasks marks it.
      Done (0.76.1): that, and a card a click hides (the task cards) is hidden, not dismissed.

## Completed

### 12. Markup, spec and robustness (completed 2026-11-27)

Found in a review on 2026-11-26 of the code and of dunst, deadd, mako, swaync and wired-notify issues.
