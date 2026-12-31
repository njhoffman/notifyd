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

### 12. Markup, spec and robustness (completed 2026-11-27)

Found in a review on 2026-11-26 of the code and of dunst, deadd, mako, swaync and wired-notify issues.
