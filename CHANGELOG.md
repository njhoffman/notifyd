# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.79.1] - 2027-01-01

### Fixed

- A hidden notification (`ctl hide`, a `hide` click, a hidden app's) stays hidden over a restart of notifyd, with its id and the end of its `--for`. It was
  closed, and its sender's next update showed it again.

## [0.79.0] - 2027-01-01

### Added

- The hint `x-notifyd-image-caption` (`notifyd-send --image-caption`, Pango markup) is drawn centered under the picture, in popups and in the center: the
  picture's colors, a name. It is cut to the picture's width, and the `image-caption` style key restyles it.

## [0.78.1] - 2026-12-31

### Fixed

- `ctl unhide`, `ctl pop --persistent` and the center's Unhide show a hidden notification although notifications are
  paused, as `ctl pop` does; nothing appeared. The screen lock still holds it back.

## [0.78.0] - 2026-12-31

### Added

- `notifyd-send` takes notify-send 0.8.9's `-n, --app-icon`, `--id-fd`, `--selected-action-fd` and
  `--activation-token-fd`.
- `match: {not: {app: discord}}`: a rule for everything but what these fields match.
- `include: [common.yaml]` in the config: other files read first, their `rules` joined, and watched for changes.
- `timeout: auto`, also in a rule: a notification stays for as long as its text takes to read, from 4 to 30 seconds.
- A list of colors in dunst's `hlcolor` hint draws the progress bar as a gradient over them; it was ignored.

### Changed

- `notifyd-send -A TEXT` without a name prints the button's place from 1, as notify-send does since 0.8.9 (it was
  from 0): a script that reads the number has to follow.
- Switching the mode (`ctl mode`, the center, the schedule) counts for open notifications: they take the look its
  rules give, and those it skips are hidden, still open, until the mode ends.
- The activation token sent with an action carries the time of the click or key, so a window manager that guards
  the focus lets the program raise its window; notifyd reports spec version 1.3, which only adds the call categories.

### Fixed

- A notification that a filter gives another's stack tag, group or text replaces it; both stayed on screen.
- A notification that replaces one by id and has the stack tag of another closes that other; both stayed open, and
  later updates by the tag went to either.
- The text of an inline reply goes to the program that sent the notification only, no longer to everything on the
  session bus (unless that program has left it).
- A notification shown again (`ctl pop`, the center), and its card in the history, keeps its progress bar, size, place,
  hidden parts and colors. Its sender's buttons stay gone: it was told that the notification closed.

## [0.77.0] - 2026-12-31

### Added

- `on-expire: hide` (also in a rule): a notification whose popup timed out stays open in the center, so its
  buttons, reply field and links still work (the newest 50, for up to 24 hours).
- The center marks what you missed since you last opened it: those cards have a colored edge (style key
  `center-unread`) until the next opening.
- `time-format`: how times are written (strftime, such as `'%I:%M %p'`), and `center.time-format`, which can
  also be `relative` (`5 min ago`).
- A rule's `group: '{template}'` says what the center's By app view groups a notification by, so the sites of a
  browser can be groups of their own.
- `center.sliders`: sliders that run your own commands, such as `ddcutil` for the brightness of an external
  monitor.
- The now-playing row has a bar of how far the track is (drag it to seek), and `⇄` or `P` switches between players
  when several have something to play; the one that changed last comes first.
- `position.monitor: all` (also in a rule, say for critical ones): a popup on every monitor.

## [0.76.3] - 2026-12-31

### Fixed

- The daemon's memory no longer grows with every notification: each D-Bus message, with the picture sent in
  it, was kept until the daemon stopped (needs GLib 2.84 or later).

### Changed

- Less CPU: a notification with a long text is drawn and updated with far less work, an animated progress bar
  wakes the daemon only for the frames it draws, and a slow timeout bar only when it has moved.
- An update of an open notification reaches `open.json` (what is shown again after a crash) within 10
  seconds instead of at once; new, closed and critical ones are still saved right away.

## [0.76.2] - 2026-12-31

### Added

- `VERSION`, the version as a plain file (a test keeps it equal to the package's), and `CLAUDE.md`, the
  guide to the code for Claude Code.
- `docs/research.md` section 7: a second survey of other notification daemons, and what was measured
  and ruled out for notifyd.

## [0.76.1] - 2026-12-30

### Fixed

- `notifyd ctl action --or-close` only invokes an action its sender calls `default`; it used to press a
  card's only button too, which is Stop on a running task's card. Such a card is dismissed now (`ctl pop
  --persistent` brings it back), or hidden when a click hides it (`click.left: hide`, `notifyd-send
  --click-hide`), so its next update does not put it back on screen. Plain `ctl action` still takes a single action as the default.

## [0.76.0] - 2026-12-30

### Added

- `notifyd ctl pop --persistent`: show the last notification that never expires (timeout 0) you dismissed
  or hid again, then, called again, the one before it. Bound to a key it is the reverse of `ctl action
  --or-close`. It passes over one whose newer version (its stack tag) is open, and exits 1 when there is
  none.

### Changed

- A notification that never expires stays again when it is shown from the center or with `ctl pop`,
  instead of leaving after the default timeout, and its entry leaves the history while it is open.
- `center.toggle-key` is `<Super><Control>grave` by default (was `<Super>grave`), for a center bound to
  `$mod+Ctrl+grave`.
- `ctl action --or-close` dismisses the notification, as a click does: its sender and the history see
  "dismissed", not "closed".

### Fixed

- One shown again from the history keeps its stack tag, so rules that match the tag style it (and its card
  in the center), and an update from its sender replaces it. It also shows when a rule skips it now.

## [0.75.1] - 2026-12-30

### Fixed

- `notifyd-send -i ICON` sends the icon as the picture (the image-path hint, with no app icon), as
  notify-send 0.8 does, so a script moved from notify-send to notifyd-send looks the same; before, it
  was only the app icon, which notifyd draws small in the header (and not at all where a rule hides
  `app-icon`). With `--image`, `-i` is still the app icon.

## [0.75.0] - 2026-12-30

### Added

- `image.wrap`: body lines under the picture use the card's full width instead of the narrow column
  beside it. A line number puts that line and the rest under the picture (the title is line 1, so `4`
  moves powerd's memory card from "0.6 of 15 GB free" on); `auto` moves the lines that start below
  the picture's bottom. Whole lines move, never part of one. The last-line row and the progress bar
  follow them, and `body.max-lines` and hovering act on them. In the config, a rule, or for one
  notification with `notifyd-send --wrap=LINE|auto` (the `x-notifyd-wrap` hint).

### Fixed

- A flood of notifications no longer stalls the daemon. While paused, each held-back arrival used to
  rewrite the whole state file (2000 arrivals took 14 s); a burst is now saved once, 100 ms after it
  (0.65 s). Notifications that are not grouped, stacked or rate-limited no longer scan every open one,
  and `rate-limit` keeps only the last COUNT arrival times however long its PER.
- At most 32 rule commands (`run`) and filters run at once; past that a `run` is skipped with one
  warning and a filter counts as failed, so a flood cannot run the machine out of processes. Buttons
  and click commands always run. One folded into a `rate-limit` flood card no longer runs `receive`.
- The record of icons, pictures and monitors that failed to load (each is warned about once) keeps
  only the last 256, so a sender using a new temporary image path for each notification no longer
  grows the daemon's memory until the next reload.
- The center's search (`/`) looks in the text as it reads, as `notifyd ctl history --grep` does: markup
  tags no longer match (`b` or `span` used to find every card with markup), `fish & chips` finds a body
  sent as `fish &amp; chips`, and Clear during a search only takes the cards you see.
- `notifyd import dunst` leaves out a duration or count it cannot read (`timeout = abc`,
  `history_length = lots`) with a note, instead of writing a config `notifyd check` rejects or
  crashing; the result is loaded before it is printed or written, and one that does not load is
  refused. An imported file that is not UTF-8 is reported as such instead of ending in a traceback.

## [0.74.0] - 2026-12-30

### Added

- `notifyd ctl action --or-close`: when no notification on screen has a default (or single) action,
  close the newest one on screen that never expires (timeout 0) instead of failing. One key can then
  answer the last popup or clear the last persistent one; it still exits 1 when there is neither.

## [0.73.1] - 2026-12-12

### Fixed

- The zsh completions of `notifyd` and `notifyd-send` run from a checkout are generated again when
  the version, the command line or the completion code changes: `bin/notifyd` and `bin/notifyd-send`
  name those files in `# zsh-complete-watch:` lines (relative paths need shell 0.234.8's
  zsh-complete). Before, the cached `_notifyd` stayed from Nov 22 until `zsh-complete generate --force`.

## [0.73.0] - 2026-12-12

### Added

- `notifyd help TOPIC` shows a page for each value the completion offers: the urgencies, renderers, log formats
  and colors, what `ctl center` and `ctl rule` do, the import sources, shells and man pages, the anchors and
  parts of `notifyd send`, any duration (`notifyd help 1h`) and each installed preset (`notifyd help nord`);
  line 1 `notifyd TOPIC - summary`, then Usage, Description and Examples. An unknown topic exits 2.
- `notifyd-send help TOPIC` does the same for notifyd-send's values (urgencies, anchors, parts, shells), and
  `notifyd-send help` prints its help; a notification titled help is sent with `notifyd-send -- help`.
- The zsh completion describes every value it offers (from the command's Arguments, else the value's page),
  presets with their descriptions, rules with whether they are on, modes and apps; `notifyd help <Tab>` offers
  the commands, the topics and the presets in groups of their own, and after `help ctl` ctl's commands. Bash
  completes the topics after `help` too.
- Both man pages have a TOPICS section.

### Fixed

- fzf-tab's help preview of a highlighted notifyd-send value ran `notifyd-send help VALUE`, which sent a
  notification titled help.

## [0.72.0] - 2026-12-12

### Added

- `notifyd manpage [notifyd | notifyd-send]` prints a man page, and notifyd-send has its own `notifyd-send(1)`
  (it was a link to notifyd(1)); `just docs` writes both, and the command list in the README, from the parser.
- The zsh completion sets the context fzf-tab's help previews read (`notifyd-ctl`, `notifyd-ctl-history`), and
  names its subcommand group `command`.

### Changed

- `notifyd --help`, every `notifyd COMMAND --help` and `notifyd ctl COMMAND --help`, and `notifyd-send --help`
  follow one layout: line 1 `NAME SUB - summary`, then Usage, Description, Commands, Arguments, Switches,
  Examples and See also, each with examples; switches as `-c, --config=PATH`, their allowed values and default
  last in parentheses. The help wraps to `$FZF_PREVIEW_COLUMNS`, `$COLUMNS` or the terminal (at most 100
  columns), is colored on a terminal or with `CLICOLOR_FORCE=1`, and plain with `NO_COLOR`.
- The man page's commands, switches and examples come from the same spec as the help, so they cannot drift.
- `notifyd-send --help` and `notifyd send --help` start about twice as fast: GObject loads only to send.

## [0.71.0] - 2026-12-11

### Added

- Shell completion offers app names (`--app`, `notifyd-send -a`), modes (`ctl mode`, `rules --mode`), the ids in the
  history (`ctl pop`, `ctl forget`, `rules --id`), common durations (`--for`, `--since`, `ctl snooze`), the anchors
  of `--position` and the parts of `--hide-parts`.
- `notifyd ctl history --ids` and `--apps`, and `notifyd ctl mode --names`, list them for scripts; `ctl status`
  shows `modes`.
- `just demo` shows flood control, snooze, do not disturb (`pause --for`, `inhibit`), the history (`--grep`,
  `stats`, `pop`, `forget --undo`), `ctl rule` on and off, the Copy button for codes and `--body-end`.

### Changed

- The man page says what `notifyd check` checks, lists the unit file and the thumbnail cache, and has examples of
  the newer commands; `notifyd --help` and `notifyd ctl --help` have more examples.

## [0.70.0] - 2026-12-11

### Added

- Durations take days and weeks (`7d`, `2w`), and `ctl history --since` and `ctl stats --since` go back further than
  30 days.
- In the center, a middle click on a closed notification forgets it and a right click shows its details.
- The center's clock, volume and brightness stay current while it is open.

### Changed

- Restarting the daemon no longer stops what it started: a browser opened from a link, a program from a button or a
  `run:` command.
- `default-action` (a click, `ctl action ID`) never presses notifyd's own Snooze or Copy button.

### Fixed

- A message with a long run of spaces after a word such as "code" froze the daemon for half a minute.
- A picture file of more than 64 megapixels is left out instead of taking seconds and gigabytes to draw.
- The center's list stays where it was scrolled to when a notification comes or changes.
- A window manager binding with Super pressed over the open center acted on a card (Super+d forgot it).
- Hiding the center in the middle of a slider drag stopped its updates.
- A date that does not exist in the config or a preset is a config error, not a traceback; so is an empty `gap:` or
  `margin-right:`, with which no popup was drawn.
- Notifications are no longer lost when the log cannot be written (a full disk, a closed terminal).
- `log.file` is opened again on a reload, so it can be rotated.
- A damaged entry in the history file no longer keeps the center from opening.
- Cover art that could not be fetched is left alone for five minutes instead of being asked for on every change.
- `notifyd-send` sends text that is not UTF-8 (with U+FFFD for the bad bytes), and one broken preset no longer
  breaks `notifyd presets`.

## [0.69.1] - 2026-12-11

### Added

- An MIT license.

### Fixed

- A notification shown again from the history stays on screen through a lock and unlock while do not disturb is on,
  as it did before the lock.

## [0.69.0] - 2026-12-11

### Added

- `notifyd ctl stats` counts the history per app and rule, by how the notifications ended (`--since`, `--json`).
- `notifyd check` tries the styles of the config, the preset and each rule, and names the line GTK refuses.
- `notifyd-send -i ./icon.png` works: a relative icon path is taken from the current directory.

### Fixed

- A notification with a `<` before a long non-ASCII word or tag (Japanese, accents) is no longer lost.
- A long button label no longer makes the popup wider than the screen: past twice the popup's width, labels are cut
  (the tooltip has all of it), and at most 12 buttons are drawn.
- A sender's infinite urgency or progress value no longer loses its notification.
- `rate-limit` forgets apps it has not heard from, so a sender that makes up app names cannot grow its memory.

## [0.68.0] - 2026-12-11

### Added

- Hiding an app takes one key or click: `H` in the center hides (or unhides) the selected card's app, and the click
  value `hide-app` does it from a popup.
- `notifyd ctl hide --for 1h` (an id or `--app`) ends on its own, for an app also across a restart.
- `notifyd ctl bar --format` has `{hidden}`, the hidden apps or how many notifications are hidden, and `notifyd ctl
  list --hidden` lists them.
- `notifyd ctl history --app NAME --grep TEXT --since 2h` narrows the history.

### Changed

- `notifyd rules` prints every setting that the rules or hints change, and reads numbers in `--hint`.

## [0.67.2] - 2026-12-11

### Changed

- `notifyd ctl pop`, or choosing a closed one in the center, shows it although notifications are paused or its app is
  hidden. A rule's rewrites (`summary`, `body`, ...) no longer run a second time on it.
- A long title end or body end is cut to half the popup's width, and no longer widens the popup.
- Enter in the center on a hidden notification unhides it.

### Fixed

- Pausing also holds back the notifications that wait for room; they came out one by one.
- Resuming shows nothing over a fullscreen window under `fullscreen: delay`.
- The urgency and hints a `filter` prints change the timeout, colors and size; odd characters it prints no longer lose
  the notification.
- A bad style value no longer empties every popup's style when the center opens.
- The center stays open while a reply or a search is typed, with the pointer off it.
- A `--body-end` is kept in the history, and bad markup in it is flagged.
- A `presets` directory made while notifyd runs is watched.
- `max-height` holds when `height` is larger.

## [0.67.1] - 2026-12-11

### Changed

- A summary is cut at 1000 characters and a body at 16,000 characters or 500 lines. One huge notification could hold up
  all the others for 15 seconds.

### Fixed

- A link that only shows when a long popup is hovered follows the rules for links: `http`, `https` and `mailto` open,
  anything else is refused, and an `action:` link invokes its action.
- A notification's control characters no longer reach the terminal through the log or `notifyd ctl`.
- With `lock.pause`, locking the screen takes the popups and the center off it, and nothing shows until it is unlocked.
- `history.size: 0` writes nothing to disk, and empties the history file.
- A rule whose regex has a group named `app`, `summary`, `body`, `category` or `urgency` no longer loses the
  notification: the group's text is used.

## [0.67.0] - 2026-12-11

### Added

- `notifyd-send --width`, `--height`, `--max-width` and `--max-height` size one popup; the maximums fit its content up
  to that. `height`, `max-width` and `max-height` do it in the config and in rules.
- `notifyd-send --position` places one popup: an anchor such as `top-center`, or pixels (`100,200`, negative from the
  right or bottom). New anchors `center`, `center-left` and `center-right`, and `position.x` and `position.y`.
- `notifyd ctl hide ID` hides a notification through its updates and replacements, until it turns critical; `hide --app
  NAME` hides an app's, new ones too. `unhide`, the Unhide buttons in the center and its `h` key bring them back.
- `notifyd-send --click-hide`, or `click: {left: hide}`, hides a popup with a click. `click` works in rules now.
- `notifyd-send --hide-parts app-name,time` leaves out parts of one popup, and `--body-end` puts text at the right end
  of the body's last line.

### Fixed

- A `~/.config/gtk-3.0/gtk.css` that imports a theme no longer restyles the popups: progress bars and buttons have
  notifyd's colors and sizes again.
- A popup whose update made it narrower stays at the edge of the monitor.

## [0.66.3] - 2026-12-11

### Fixed

- The notification center always opens at the top with the newest notification selected. It came back where it was
  left, so newer ones could be out of sight above.

## [0.66.2] - 2026-12-10

### Fixed

- Reaching for a popup's button from below no longer expands the body, which pushed the button out from under
  the pointer. Only the pointer on the text expands it; over the buttons it keeps its size.
- A pointer that comes straight onto a popup's button stops the popup's clock, as elsewhere on it.

## [0.66.1] - 2026-12-09

### Changed

- The tests run in parallel: `just test-setup` once, then `just test`.

### Fixed

- Closing all notifications, or several by app, no longer puts waiting ones on screen for a moment first.
- Stopping with hundreds of notifications open is much faster. `--replace` could give up on the old
  daemon before it had saved, and lose or repeat entries in the history.

## [0.66.0] - 2026-12-09

### Added

- `ctl bar --format` takes `{snoozed}` and `{inhibit}`, and `--follow` updates when a notification is
  snoozed, waits for room or cannot be drawn.
- `ctl unsnooze [ID]`, and `z` on a snoozed card in the center, end a snooze early.
- `u` in the center, and `ctl forget --undo`, put back what was last cleared or forgotten (until
  notifyd restarts).
- `notifyd rules --id ID` explains one that came, open or in the history; `--mode`, `--process`,
  `--parent`, `--category`, `--icon`, `--stack-tag`, `--desktop-entry` and `--fullscreen` set the other
  fields rules match on. It follows the running daemon's mode and `ctl rule` switches (not with `-c`).
- `ctl status` says when the running daemon is another version than the one installed.

### Changed

- Tests run on GitHub for each push; they pick their own X displays and ask the daemon over D-Bus.
- In the center, Clear and `C` during a search clear only what matches it.
- Picture files are no longer drawn larger than they are, and history thumbnails are saved at twice
  `image.size` rather than 64 px, so they stay sharp.
- A snooze ending on another day shows that day in the center.

### Fixed

- A pause by hand while `ctl inhibit` runs lasts over a restart.
- `rate-limit` no longer folds together held-back notifications restored at a restart, or ones brought
  back with `ctl pop`.
- A rule's rewrite is no longer applied twice to a notification restored at a restart.
- Notification ids go on after the history is cleared, so an id a script kept cannot replace another
  application's popup.
- `ctl history -n -1` is an error message, not a traceback.
- With the history grouped by app, a group's count and × cover all of it, not only the cards loaded.
- The center no longer warns about pictures of history entries that were deleted.
- notifyd starts on Ubuntu 24.04, whose GLib bindings lack a call it used.
- At login, notifyd started by a notification before X is up waits for it instead of failing.
- `ctl inhibit` no longer uses a deprecated GLib call.

## [0.65.0] - 2026-12-09

### Added

- Notifications open when notifyd crashes are no longer lost: at the next start they are in the history
  (closed: crash, counted as missed), and critical ones show again.

## [0.64.0] - 2026-12-09

### Fixed

- A timed pause, a timed mode and a snooze end on time after the machine slept; they ended late by as
  long as it had been asleep.
- A snoozed notification no longer swallows new ones from its app (with `group-by`, `rate-limit` or
  repeats of the same message): they show as usual. An update that turns it critical shows at once.
- A sender whose process name is not plain text (the kernel cuts names at 15 bytes, perhaps in the
  middle of a character) no longer gets an error instead of its popup, nor stops `lock.pause`.
- A command started by a button, a click or a rule's `run` is no longer killed after 10 minutes, which
  closed applications opened that way.
- With `group-by` or `rate-limit`, a critical notification is no longer replaced by a lesser one from
  the same app: that one gets a card of its own.
- Config mistakes that used to load and then lose every popup are errors `notifyd check` names: a
  section that is not a mapping (`image: 50`, `position: top-right`, `style: {classes: {accent: red}}`),
  `group-by: 5`, `snooze-default: never`, and a duration that is endless or over 49 days. An empty
  section (`position:`) means its defaults.
- `notifyd check` warns of an unknown key inside a section, such as `position: {anchr: top-left}`.

## [0.63.2] - 2026-12-09

### Fixed

- Running the test suite (or `tools/compare.sh` or `tools/gallery.sh`) no longer deletes the saved
  thumbnails in `~/.cache/notifyd/thumbs`, which the notification center and history show.

## [0.63.1] - 2026-12-09

### Fixed

- One-color icons no longer vanish into the card: a black icon on a dark card (Android's Weather,
  Tinder or Calendar through KDE Connect), or a white one on a light card, is drawn in the text color,
  in popups and the center. Color icons and photos are unchanged.

## [0.63.0] - 2026-12-05

### Added

- Search in the notification center: `/` filters the open and closed cards as you type, by summary,
  body or app, through the whole history (not only the first page). `Enter` or `Down` keeps the
  filter and hands the keys back to `j`/`k`; `Esc` clears it, and the next `Esc` closes the center.

## [0.62.0] - 2026-12-05

### Added

- Flood control: `rate-limit: {count: 5, per: 10s}` (top level or in a rule). Past `count` new
  notifications from one app within `per`, the rest fold into one card that counts them (`×N`) until
  the app calms down. Nothing is lost: each one the card stood for is kept in the history. Updates of
  an open card (progress bars, stack tags) do not count.

## [0.61.0] - 2026-12-05

### Added

- Snooze: `notifyd ctl snooze ID [DURATION]`, `z` in the center, and a rule key `snooze-buttons: [10m,
  1h]` for buttons on the popup hide a notification and show it again later as itself: it stays open,
  so its sender's actions still work. `snooze-default` (10m) is the length without one. Snoozed ones
  show in `ctl list` (state `snoozed`) and on center cards ("snoozed until 14:30"), come back held if
  notifications are paused then, and are kept across a restart.

## [0.60.0] - 2026-12-04

### Added

- `notifyd ctl inhibit [--reason TEXT] -- COMMAND` runs a command and holds notifications back, as
  `pause` does, until it exits, then shows what waited; it exits with the command's status. Several
  can overlap; a pause already on (or one by hand meanwhile) stays when they end, and a plain `resume`
  ends them early. The hold goes on across a daemon restart, and ends if `ctl inhibit` is killed.
  `ctl status` shows `inhibited_by`.

## [0.59.0] - 2026-12-04

### Added

- A brightness slider in the notification center, under the volume, for the screen backlight
  (`center.brightness`, on by default). It shows only when `brightnessctl` finds a backlight, so
  desktops never see it, and never goes below 1%.

## [0.58.0] - 2026-12-04

### Added

- `notifyd ctl action --pick` chooses among the actions of every open notification (or of one id) in
  fzf, and `ctl action --menu 'rofi -dmenu'` does the same in any dmenu-style picker, for a key binding
  with no terminal. `ctl list --json` gives each notification's `action_labels`.

## [0.57.0] - 2026-12-04

### Added

- `schedule:` windows of the week that start do not disturb or a mode, e.g.
  `{pause: true, from: '22:00', to: '07:00', days: weekdays}` or
  `{mode: focus, from: '09:00', to: '12:00', days: [mon-fri]}`. When a window opens, a pause or mode
  starts that ends with it (as `ctl pause --for` does), once per opening: a change by hand inside the
  window holds until the next one, also across a restart. A daemon started inside a window starts it
  for the time left.

## [0.56.0] - 2026-12-04

### Added

- `notifyd ctl rule NAME on|off|toggle` turns rules on and off in the running daemon, by name,
  without editing the config: open notifications take their new look, and the choice is kept across
  restarts and reloads. `notifyd ctl rule` lists every rule name with on or off, `ctl rule NAME` shows
  one, `--names` prints the names (shell completion uses it), and `ctl status` shows `rules_off`.
- Rule key `enabled: false` starts a rule off.

## [0.55.6] - 2026-12-04

### Changed

- The man page's `notifyd ctl status` names every field it shows (locked, mode, missed, deferred,
  history and the timed pause and mode), and `docs/design.md` notes where the daemon as built
  differs from the original design.

## [0.55.5] - 2026-12-04

### Changed

- An animated progress bar (`progress.animation`) at 0% stays still: it drew nothing that moves but
  was redrawn 30 times a second for as long as it showed.

### Fixed

- With `lock.pause`, a config reload that changed `lock.processes` while the screen was locked (seen
  through logind only) let held-back notifications out over the lock screen for one poll (2 s).
- A popup updated by its sender while the pointer rested on it (a chat edit, a progress update) cut
  its body back to `body.max-lines` until the pointer moved; it now stays shown in full.
- An update of a notification held back by do-not-disturb was not saved, so a restart brought back the
  old text; and an update that raised it to critical stayed held (or waiting for a fullscreen window)
  although a new critical one shows at once. It is saved, and a critical update shows (the screen
  lock still holds it).
- `notifyd-send --listen ID` right after sending said "no open notification" when a rule's `filter`
  was still running for it. `notifyd ctl list` now lists such notifications too (state `filtering`),
  and `--listen` refuses options that only shape a notification it does not send (`-A`, `-r`, `-u`,
  `-w`, `--no-wait`, `--keep-actions` and the rest) instead of ignoring them.
- A filter command printing `NaN` or `Infinity` for `progress` lost the notification (never shown, no
  close signal, a `notifyd-send -w` on it waiting forever). Such a value is refused with a warning, a
  progress above 100 or below 0 is clamped, and any error applying a filter's output shows the
  notification as far as it applied.
- Editing a preset file reloads a daemon that runs without a config file (on the defaults) again;
  since 0.52.1 only one with a config file did.

## [0.55.4] - 2026-12-04

### Fixed

- `notifyd daemon --replace` could lose the replaced daemon's history and state (pause, mode, held
  notifications): it read them as soon as it owned the bus name, while the old daemon was still
  writing them on its way out, so with many open notifications nearly all of their history entries
  were gone. It now waits for the old daemon to exit (at most 3 s) before reading, and answers calls
  that arrive meanwhile once it has.

## [0.55.3] - 2026-12-04

### Fixed

- `notifyd ctl forget 0` cleared the whole history, so a script's `forget "$id"` with an empty or
  zero id lost everything. The ids that `ctl forget`, `pop`, `close`, `action` and `reply` take must
  now be 1 or more (use `forget --all` to clear it), and a negative or too large id is a usage error
  instead of a traceback.
- `notifyd ctl` with an unreachable session bus (a stale `DBUS_SESSION_BUS_ADDRESS`) says so in one
  line instead of a traceback, and `ctl bar --offline TEXT` prints TEXT then, as it does when the
  daemon is not running.

## [0.55.2] - 2026-12-04

### Fixed

- A popup that the pointer left straight from one of its buttons stayed held, with its body expanded
  and its clock stopped, until the pointer crossed it again (a regression in 0.55.1). The popup's
  window now notices that leave too.

## [0.55.1] - 2026-12-04

### Fixed

- Moving the pointer onto a popup's action button no longer collapses its expanded body. The button's
  own input window made the popup see a leave, so a capped body (such as an incoming Gmail popup)
  shrank and moved the button out from under the pointer, and it could not be clicked. A leave now
  counts only once the pointer is outside the popup.

## [0.55.0] - 2026-12-03

### Added

- Style keys `button.padding` and `button.size` (the label's font size) for action and center buttons.

### Changed

- Buttons are smaller by default: 1x6 px padding, labels at 90%, and no GTK theme minimum height.

### Fixed

- A popup that opens (or is moved by the stack) under a resting pointer now expires on time. Before,
  it counted as hovered and stayed up until the pointer moved off it, as tall KDE Connect Gmail
  popups did. The clock now stops only once the pointer moves on the popup.

## [0.54.1] - 2026-12-02

### Fixed

- The test suite's center test no longer times out on a busy machine: it is three tests (mode picker,
  volume and grab; history cards; now-playing text and cover art), each well inside its timeout.

## [0.54.0] - 2026-12-02

### Added

- Progress bar styles: `progress.fill` (`solid`, `gradient` over `colors` laid out across the whole
  trough, or `striped`) and `progress.animation` (`shimmer`, `flow` or `pulse`), in any combination,
  plus `progress.radius`. Animations run on popups while the value is under 100 (center cards and
  full bars stay still) and keep their pace across updates. A sender's `--highlight` recolors a styled
  bar and keeps its fill and animation. `notifyd check` warns about an unknown fill or animation. The
  demo's progress section shows each style.

## [0.53.0] - 2026-12-02

### Added

- `notifyd-send --no-wait`: send actions and return at once (with `-p`, the id) instead of waiting for
  one, so a sender can keep updating a notification that has buttons.
- `notifyd-send --listen ID`: send nothing and print the key of the action chosen on notification ID
  (each one until it closes, with `--dont-quit-on-action`); exits 1 at once when notifyd has no open
  notification ID. With `--no-wait`, one long-lived listener serves any number of updates.
- The `x-notifyd-keep-actions` hint (`notifyd-send --keep-actions`): a replace that sends no actions
  keeps the sender's actions (and `action-icons`) of the notification it replaces, so a progress update
  leaves its Stop button alone. Rule buttons are added fresh and the new rules' `actions.drop` applies.

## [0.52.4] - 2026-11-28

### Changed

- `just test` runs the suite through `test-progress` when it is installed (`pytest -v` read per test:
  progress, kept runs, and with `TEST_PROGRESS_NOTIFY=1` a notification with a progress bar), else pytest
  alone as before.

## [0.52.3] - 2026-11-28

### Fixed

- `notifyd ctl` usage errors exit 2 as the man page says (`close` with neither id nor fields, `forget` with
  no argument, `mode --for` without a mode, `--for` without a unit); `ctl forget ID` of an unknown id
  fails like `pop` and `close` do instead of printing `forgot 0`; `--for never` says to leave `--for` out.
- `notifyd import deadd` takes the popup margins from `notification.popup` (`margin-top`, `margin-right`;
  `margin-between` becomes `gap`) over the top-level ones, and `--css` with a path that does not exist
  is an error.
- `notifyd help ctl <TAB>` completes ctl's commands in bash and fish (it offered the top-level ones).
- `ctl bar` takes format specs (`{shown:02d}`, `{shown:>2}`).
- The screen-lock check asks logind without waiting, so a slow logind cannot stall the daemon.
- No session bus is a one-line error instead of a traceback; the man page gives `rules --timeout` as a
  duration.

## [0.52.2] - 2026-11-28

### Fixed

- Saving the config reloads once the editor is done (one reload per save, not three), and never from
  a moment when the file is missing: an editor that renames the old file away before writing the new one
  (vim's backup) or removes and recreates it made the daemon load the defaults for a moment, dropping its
  rules and preset and cutting a larger history down to 100 entries. A symlinked config is followed to
  its target.
- `notifyd daemon --replace` reads the history and state files only once it owns the notification bus
  name, so the entries and state the replaced daemon saved on its way out are kept.
- A daemon that never got the bus name (another one runs) exits without touching the history or state
  files, and the systemd unit restarts it only on failure: with `notifyd daemon --replace` in a terminal,
  the unit's replaced daemon came back every 5 seconds, rewriting the state each time.
- `notifyd ctl preset` (and a reload) rebuilds an open notification center, whose styles went with the
  rest (0.51.10).

## [0.52.1] - 2026-11-28

### Fixed

- The notification center shows the volume row after a quick open and close (pactl answering while it
  was hidden left it out until something else rebuilt it), and drops it when pactl went away.
- An open center moves with the monitors when they change, as the popups do.
- `notifyd ctl bar`: an unknown placeholder in `--format` is an error naming the ones there are (it was a
  traceback); with `--follow` the line updates when notifications are dismissed or closed; `{shown}`
  counts as something to show when the format uses it.
- A rule that sets `history.size` or `history.persist` is a config error saying they are daemon-wide (a
  rule can set `history.keep`); they used to be ignored.
- The center's history cards keep their styles while it is open, and a rebuild loads its new styles
  at once: with many distinct styles a popup closing made the cards flash unstyled.
- `notifyd rules --timeout` takes a duration (8s, 1500ms, never) like everything else; the docs list
  `ctl reply`, and the man page gives `fade` as durations.

## [0.52.0] - 2026-11-28

### Changed

- More settings are checked when the config loads, so `notifyd check` finds what used to fail or do
  nothing at runtime: `max-visible`, `center.width` and `center.cards` must be numbers; the on/off
  settings (`stack-duplicates`, `indicate-waiting`, `center.*`, `history.keep`, ...) true or false
  (`"no"` counted as true); `center.side`, `log.level`, `log.format` and `log.color` one of their
  values; `position.margin` a number or [vertical, horizontal]; `click.*` dismiss, dismiss-all,
  default-action, none or "exec: COMMAND"; and a rule's `preset` must exist. A config the daemon loaded
  before may now be refused: `notifyd check` says what to change.
- `notifyd check` (and `notifyd rules`) exit 2 for a config error, as documented (it was 1, as for
  warnings), and `-c PATH` with a path that does not exist is an error instead of checking the
  defaults.
- A notification whose rule names a preset that cannot be loaded falls back to the config's preset,
  not to deadd.

## [0.51.10] - 2026-11-28

### Fixed

- The notification center no longer closes when a popup, or its own help or details window, opens
  under the pointer: only the pointer really leaving it counts (`center.hide-on-leave`).
- `notifyd ctl preset NAME` (and `notifyd presets --pick`) restyles the notifications already open,
  waiting or held, not only new ones; a rule's own `preset` still wins.

## [0.51.9] - 2026-11-28

### Fixed

- A rule's `body: {max-lines: N}` sets the body's line cap as documented; it was taken for a body
  rewrite and made every notification the rule matched fail.
- Rewrite templates (`summary`, `body`, `app`, `stack-tag`) are checked when the config loads:
  `'set {x'`, `'{0}'` and the like are config errors (`notifyd check` names them) instead of
  failing each matching notification. Literal braces are written `{{` and `}}`.

## [0.51.8] - 2026-11-28

### Fixed

- The default-action key (`ctl action` without an id) goes by arrival, so a notification that waited
  for room does not outrank later ones, and skips an action with an empty key. A lone inline reply
  still counts: it opens the reply field.
- A copied one-time code is cleared even when a clipboard manager has taken the clipboard over (it is
  emptied, only while it still holds the code), without a nested main loop in the timer.
- After a reload, or a replace that moves a notification to another stack, a stack over `max-visible`
  sends its newest extras back to the front of the waiting queue; what shows next after a reload is
  measured with the new styles.
- Desktop-entry icons are looked up through `GioUnix.DesktopAppInfo` where GLib has it, so PyGObject
  3.56 no longer warns that `Gio.DesktopAppInfo` is deprecated.

## [0.51.7] - 2026-11-27

### Fixed

- A media player's metadata of the wrong type (a number for the title, a list with numbers in it for
  the artist) is left out instead of breaking the notification center while that player is active.
- Two cover downloads finishing together no longer lose one to the other's cache prune.
- The desktop-entry icon cache is capped (256), since senders can send any desktop-entry.
- `notifyd import deadd` reports what it cannot use instead of a traceback: `default-timeout: 5s`
  is read as a duration, a malformed modification is skipped, and bad YAML or a config that is not a
  mapping is an error with the file name. `notification-center` is reported once, and no longer as
  "not built yet".

## [0.51.6] - 2026-11-27

### Fixed

- `notifyd-send` reports numbers it cannot send as usage errors instead of tracebacks: `-r`/`--close`
  outside 0 to 4294967295, `-t` outside -1 to 2147483647, and `byte:`/`int:` hints out of range.
- A `sound-file` or `sound-name` hint is never taken as one of the player's options (`--server=...`);
  `file://` URIs are percent-decoded, so paths with spaces play.
- A `filter` command whose own child keeps its output open no longer holds the notification back
  forever: it shows unchanged at the timeout as intended.

## [0.51.5] - 2026-11-27

### Fixed

- `copy-code` copies the code, not the first number after the word: "Your OTP for txn of Rs 5000 is
  482913" (the form Indian bank texts use) copies 482913, and amounts with decimals no longer hide it.
  A code counts right after its word ("login code: 734 912", "PIN 5521"), after "is" later in the
  sentence, or before "is your ... code" / "to verify"; "Zip code 90210", "Error code 5003",
  "code review for PR 4821" and "pin the 2023 roadmap" get no button. "Your token is 482913" and
  "Enter 482913 to verify" work again (lost in 0.49.5).

## [0.51.4] - 2026-11-27

### Fixed

- `notifyd-send --replace-name` keeps its ids only in a directory that is this user's own (the /tmp
  fallback without `XDG_RUNTIME_DIR` included), writes them to a fresh temporary file and never
  through a link, so another local user cannot make it overwrite a file; concurrent calls no longer
  lose each other's ids, and an ids file that is not a name-to-id mapping is ignored instead of a
  traceback.
- The log file (`log.file`) is readable by the user only, as history and state are: it holds
  notification bodies, one-time codes too. An existing one is tightened when opened.

## [0.51.3] - 2026-11-27

### Fixed

- `history.size` is checked: a negative or non-numeric size, `size: null` (an unbounded history,
  rewritten in full every two notifications) or `history` that is not a mapping is a config error;
  they crashed the daemon at start, or left a reload half applied.
- A damaged history file no longer stops the daemon or breaks the center and `ctl pop`: bytes that are
  not UTF-8 are replaced, and lines that are not a usable entry (no id, an unknown urgency, text fields
  that are not text) are left out with a warning.
- A config file that is not UTF-8 is a config error (with the byte) instead of a crash, on start and on
  `ctl reload`.

## [0.51.2] - 2026-11-27

### Fixed

- An app that closes its notification (CloseNotification, or `ctl close ID`) while an update of it waits
  for its `filter` no longer sees that update pop up afterwards as a new notification (0.49.2).
- Stopping the daemon sends one NotificationClosed per held notification, also when an update of it was
  still in its filter (it sent two, and kept the update in the history).
- A timed pause or mode in the state file that ends more than 30 days ahead (0.49.0 could write one)
  ends at start with a warning instead of keeping the daemon from starting.

## [0.51.1] - 2026-11-27

### Fixed

- A sender can no longer restyle or hide other notifications through dunst's color hints
  (`bgcolor`, `fgcolor`, `frcolor`, `hlcolor`): a hint is used only when it is a color (#rgb,
  #rrggbb, rgb()/rgba(), a name; dunst's #rrggbbaa now works too), and no style value can end its CSS
  rule. A hint like `red; } * { opacity: 0; }` used to hide every later popup and the center.
- A style value GTK cannot read (a typo such as `radius: 5 px`) costs only the notifications using it
  their style, with an error in the log; it used to drop the style of every popup.

## [0.51.0] - 2026-11-27

### Added

- `notifyd ctl action` without an id invokes the default action of the newest notification on screen
  that has one, or exactly one action of its sender's (notifyd's own buttons and Copy do not count), so a
  key binding can answer the last popup, e.g. open the Claude Code session it names. It exits 1 when
  nothing on screen has one (D-Bus: `InvokeDefault`).

## [0.50.0] - 2026-11-27

### Added

- A copied one-time code leaves the clipboard and the primary selection after `copy-code-clear`
  (default 1m) if they still hold it, so a later paste or middle click does not bring it back;
  anything copied since stays. `never` keeps it (offered to a clipboard manager as before).

## [0.49.5] - 2026-11-27

### Fixed

- `copy-code` offers a Copy button only for real one-time codes: the code words count as whole words
  ("Barcode 123456", "pinned" no longer do), "security", "login" and "token" only as "... code", and
  digits before the word need "is your" or "as your" ("482913 is your verification code"). Years,
  battery sizes and phone numbers next to such words no longer get a button.

## [0.49.4] - 2026-11-27

### Fixed

- `ctl pause --for` and `ctl mode --for` take at most 30 days. Longer ones overflowed GLib's timer and
  left a pause end in the state with the daemon not paused.

## [0.49.3] - 2026-11-27

### Fixed

- `ctl reload` moves open, waiting and held notifications to a changed `position` (or a rule's): they
  used to stay in the old corner while new ones started another stack. A larger `max-visible` shows
  waiting ones at once.
- A replacement that a rule's `position` puts in another stack frees its place in the old one, so the
  oldest waiting notification there shows (it used to wait while the stack stood empty). The stack it
  moves to may hold one over `max-visible` until one closes.

## [0.49.2] - 2026-11-27

### Fixed

- An update that replaces an open notification while its `filter` runs is no longer lost when the
  open one closes first (it expired or was dismissed): it shows as a new notification once the filter
  answers.
- Notifications still waiting for their filter count for stack-tag, `group-by` and duplicate
  replacement, so a burst of filtered volume notifications replaces one popup instead of opening one
  each. `ctl close-all` and `ctl close --app ...` close them too.
- A notification brought back from the history (`ctl pop`) is not filtered a second time.

## [0.49.1] - 2026-11-27

### Fixed

- A timed pause (`ctl pause --for`) that ran out while notifyd was down no longer puts what it held
  back on screen before the daemon can draw it: those popups had no window, expired unseen, counted as
  missed and sent no NotificationClosed. The pause now ends once the daemon is up.

## [0.49.0] - 2026-11-27

### Added

- A notification whose text holds a one-time code ("Your verification code is 123456", "G-482913",
  "login code: 734 912") gets a `Copy 123456` button: it puts the code on the clipboard and the primary
  selection and dismisses the notification, without telling the sender. A code needs a word such as
  code, OTP, PIN, passcode or verification near it, so years, prices and order numbers do not count.
  `copy-code: false` in a rule turns it off.

## [0.48.0] - 2026-11-27

### Added

- Inline reply (`inline-reply`, as KDE Connect and chat apps send it): the popup shows a Reply button
  that opens the center on that card with a text field holding the keyboard; Enter or Send emits
  `NotificationReplied` and dismisses it. `r` in the center focuses the selected card's field, `Esc`
  leaves it, and a draft survives the center being rebuilt. The sender's
  `x-kde-reply-placeholder-text` and `x-kde-reply-submit-button-text` are used.
- `notifyd ctl reply ID TEXT` replies from a script; a rule's `run-on: [action]` hook gets the text as
  `NOTIFYD_REPLY`.

## [0.47.0] - 2026-11-27

### Added

- A rule can set `position` (`anchor`, `margin`, `gap`, `follow`, `monitor`): what it matches goes in
  a stack of its own, laid out from its own anchor on its own monitor, so a volume bar can sit at the
  bottom center while chat stacks at the top right. Each stack has its own `max-visible` room, waiting
  order and `+N`, so a full chat stack never holds the volume bar back.

### Changed

- An unknown `position.anchor` is a config error; it used to fall back to the right edge.

## [0.46.0] - 2026-11-27

### Added

- `notifyd ctl pause --for 1h` (and `toggle --for`): do not disturb that resumes on its own, also
  across a restart of the daemon. A plain `pause` or `resume` replaces it.
- `notifyd ctl mode NAME --for 30m` switches back to the mode before it after that long.
- `notifyd ctl close --app Slack --summary '/build/i'` closes every open notification whose fields
  match (also `--body`, `--category`, `--urgency`, `--stack-tag`, `--desktop-entry`), as rules match.
- `{missed}` in `notifyd ctl bar --format`: how many notifications expired without being clicked or
  closed since the center was last opened (kept across a restart). Opening the center clears it; a bar
  whose format leaves it out behaves as before.
- Durations take hours: `1h`.

## [0.45.0] - 2026-11-27

### Added

- A rule's `filter: CMD` rewrites a notification before it shows: the command gets the notification
  as `NOTIFYD_*` variables and JSON, and prints a JSON object with any of `summary`, `body`, `icon`,
  `urgency`, `progress`, `hints` and `skip`. The notification waits for it up to `filter-timeout`
  (default 500ms) while D-Bus replies and other notifications go on; a failure or a timeout shows it
  unchanged with a warning. A notification replaced or closed while its filter runs ignores the late
  answer.

## [0.44.0] - 2026-11-27

### Added

- `position.monitor` takes an output name as `xrandr` lists it (`DP-1`, any case), so the stack stays
  on that screen when a layout change renumbers the monitors. An unknown name warns once and uses the
  primary monitor.
- `position.follow: focus` puts the stack on the focused window's monitor (`position.monitor` when
  nothing has focus).
- `notifyd import dunst` maps `follow = keyboard` to `follow: focus` (it used to follow the mouse) and
  keeps dunst's `monitor`.

### Changed

- An unknown `position.follow` value is a config error; it used to act as `none`.

## [0.43.0] - 2026-11-27

### Added

- `run-on: [receive, action, close]` runs a rule's `run` command when one of its actions is invoked
  and when it closes, not only when it arrives (still the default). `NOTIFYD_EVENT` says which, with
  `NOTIFYD_ACTION` (the action's key) or `NOTIFYD_CLOSE_REASON` (expired, dismissed, closed,
  undefined); a notification replaced by a newer one runs no close hook.
- A click can run a command: `click.middle: 'exec: CMD'` runs CMD with the notification's `NOTIFYD_*`
  variables (`NOTIFYD_EVENT=click`, `NOTIFYD_BUTTON`) and dismisses it.

## [0.42.0] - 2026-11-27

### Added

- A rule can leave out some of a sender's actions: `actions: {drop: [settings, /^mute/i]}` matches an
  action's key or its label, as text or a regex, so Chromium's "Settings" button goes while the rest
  stay. A dropped action is not drawn and cannot be invoked; a rule's own `buttons` are kept.

## [0.41.0] - 2026-11-27

### Added

- Popups tell screen readers (Orca) what they are: the notification role (alert for a critical one),
  the summary as their name and the body as their description, without markup. A replaced
  notification updates them.

## [0.40.1] - 2026-11-27

### Fixed

- The daemon catches its signals (SIGINT, SIGTERM, SIGHUP, SIGUSR1) with `GLibUnix.signal_add` where
  GLib provides it, so PyGObject 3.56 no longer warns that `GLib.unix_signal_add`
  is deprecated; systems without GLibUnix keep the old call.

## [0.40.0] - 2026-11-27

### Added

- `style.body.line-spacing` (px) leaves a gap between the body's lines, wrapped ones too, so tags (span
  backgrounds) that wrap to a second line no longer touch. In a rule:
  `style: { body: { line-spacing: 2 } }`.

### Fixed

- The docs no longer say a class's `line-height` keeps wrapped tags apart: Pango draws a span's
  background over its whole line, so `line-height` only makes the tags taller.

## [0.39.0] - 2026-11-27

### Added

- A named class can set `line-height` (Pango's `line_height`, 1.50 and later): the lines its text is
  on get taller, so tags that wrap to a second line no longer sit on top of each other (a span's
  background has no padding). In a rule: `style: { classes: { tag: { line-height: 1.3 } } }`.

## [0.38.0] - 2026-11-27

### Added

- A warning for an icon or picture that does not load, once per name or path per run (a reload
  counts again): which part it was (app icon, the image-path hint, an icon.name or image.path setting,
  a .desktop file's icon) and why: no such file, not an image, a relative path, a remote URI, or an
  icon the theme lacks, with close names (`firefx`: close: firefox). They used to be left out silently.
- `notifyd check` flags `icon.name` and `image.path` settings, in the config and its rules, that would
  not draw.
- `notifyd icons [PATTERN]`: the icon theme's names with their context (`--context`, `--contexts`,
  `--theme`, `--names`, a glob); `notifyd icons --pick` browses them in fzf, drawing each in the
  preview (chafa, on the background the theme is drawn for) and in a popup as you move; enter prints
  the name, ctrl-y copies it. Works without a display (the theme then comes from GTK's settings.ini
  or gsettings).

## [0.37.1] - 2026-11-27

### Fixed

- An `action:KEY` link is drawn as the sender styled its text again: GtkLabel drew it in the theme's
  link color, underlined, over the sender's span, so the Claude Code input notification's project tag
  lost its white-on-blue look. notifyd now unwraps action links before GTK sees them and finds a click
  on their text itself (left button; the pointer turns into a hand over one), in popups and on open
  center cards. http, https and mailto links are unchanged.

## [0.37.0] - 2026-11-27

### Added

- Action icons: notifyd advertises the `action-icons` capability, and when a notification sets the
  hint each action's key is an icon name drawn as an icon button, its text the tooltip (a key the icon
  theme lacks stays a text button). `notifyd-send --action-icons` sets the hint.

## [0.36.0] - 2026-11-27

### Added

- Eleven presets modeled on themes people use with other daemons, each naming its source at the top
  of its file: `catppuccin-mocha`, `catppuccin-latte` (light), `dracula` (a left stripe colored by
  urgency, from dracula/swaync), `gruvbox` (wired's default), `nord`, `rose-pine` (background and title
  tinted by urgency), `kanagawa`, `one-dark`, `solarized-light` (text and frame colored by urgency),
  `swaync` (SwayNotificationCenter's default) and `xfce-retro` (xfce4-notifyd's Retro). There are 17
  in all; `docs/presets.md` shows each.
- `tools/with-daemon.sh`: runs a command against a private notifyd (its own session bus, a config, a
  temporary history), for the demo and the preview.

### Changed

- `just preview` shows every preset side by side, one sample card each, all on screen at once (one
  private daemon per column) until Enter; `--urgency critical` compares how each shows urgency, and
  preset names limit it. `--each` steps through them one at a time with `ctl preview`'s five samples.
  It used to cycle the presets on the daemon you run.

## [0.35.1] - 2026-11-27

### Fixed

- Two history entries with the same id closed within one millisecond (a sender reusing its
  `replaces_id`) no longer share one image-data thumbnail: the second overwrote the first's picture,
  and forgetting either entry deleted it for both. Thumbnail names now carry a sequence number.

## [0.35.0] - 2026-11-27

### Added

- deadd's control messages: a notification with the hint `deadd-notification-center` (true or 1) and a
  `type` of `pausePopups`, `unpausePopups`, `clearPopups`, `clearInCenter` or `reloadStyle` pauses,
  resumes, clears the popups, forgets the history or reloads the config, and is never shown or kept.
  Scripts written for deadd (`notify-daemon` clearing popups) keep working.

### Fixed

- dunst's `fgcolor` hint (`notifyd-send --fg`) colors all of a notification's text, as in dunst: the
  title, title end, body, count, app name and time (those two a little dimmer) and the urgency's text
  color, where presets that color those parts kept their own colors. A matching rule's `foreground`
  still wins over it.

## [0.34.0] - 2026-11-27

### Added

- `notifyd-send`, the sender as its own command (`notifyd send` stays): notify-send and notify-send.py
  in one, for any notification daemon. `just install` links it and its man page.
- notify-send.py's forms: `--replaces-id`, `--dontQuitOnAction`, several values after one `--hint`
  or `--action` (`--action yes:Yes no:No`), and `\n`, `\t` in the summary and body; notify-send's
  `-v/--version`.
- Flags for the hints notifyd and dunst understand: `--title-end`, `--desktop-entry`, `--sound-name`,
  `--sound-file`, `--suppress-sound`, `--resident`, and `--fg`, `--bg`, `--frame`, `--highlight`
  (dunst's color hints). `-h variant:NAME:TEXT` sends any GVariant.
- `notifyd-send --completion zsh|bash|fish`; `just completions` writes them next to notifyd's.
- `just demo` (`tools/demo.sh`): a tour of the fields, urgency, markup, pictures, progress, actions,
  replacing, stacking, styles, rules, presets and the center, sent with `notifyd-send` to a private
  daemon running `examples/demo.yaml` on your display; `--step`, `--section NAME`, `--live`.

### Changed

- With actions, `notifyd send` exits after the first action chosen, as notify-send and notify-send.py
  do; it used to wait until the notification closed, forever for a resident one.
  `--dont-quit-on-action` waits as before.
- `--image` takes an icon name too (a value with no slash that is not a file), instead of making a
  `file://` URI of it.

## [0.33.0] - 2026-11-27

### Added

- A link `<a href="action:KEY">` in a notification's title, title end or body invokes that notification's own action KEY when clicked (`default` too, which has no button), as its button would; the sender gets `ActionInvoked`. A card in the center that has already closed does nothing. Senders can make a tag or word the thing to click, as the Claude Code input notification in `~/.shell` does.

## [0.32.1] - 2026-11-27

### Fixed

- The `x-notifyd-title-end` hint is kept in the history (`title_end` in `history --json`), so center
  cards and `ctl pop` show it as the popup did.

## [0.32.0] - 2026-11-27

### Added

- The hint `x-notifyd-title-end` (Pango markup) is drawn at the right end of the title's line,
  never cut short, plainer and dimmer than the title; the new `title-end` style key restyles it.
  musicman puts a song's rating and Liked Songs heart there.
- Style parts (`title`, `body`, `appname`, `time`, `count`, `title-end`) take `opacity`.

## [0.31.0] - 2026-11-27

### Added

- `i` in the notification center shows the selected card's details in a small window: app,
  summary, body as sent, app icon, image or thumbnail, urgency, category, stack tag, the rules that
  matched, timeout, markup, mode, actions, sender (pid, process, parent, desktop entry), when it
  arrived and, for history, how and when it closed. Any key closes it.

## [0.30.0] - 2026-11-27

### Added

- The center's buttons have icons: Do not disturb, By app and Clear show a symbolic theme icon
  before their label, the player's previous / play-pause / next are icons, and all of them have
  tooltips naming their key. `center.buttons` take an optional `icon: NAME`.

## [0.29.1] - 2026-11-27

### Added

- `Ctrl+[` closes the notification center, as Escape does (as in a terminal).

## [0.29.0] - 2026-11-27

### Added

- A "By app" button in the center (and the key `a`) switches the history between grouped by app and
  one list; `center.group` is where it starts, and a reload goes back to it.

### Fixed

- Center cards are as compact as the popups: the close mark is as tall as the header text (a
  button made every card about 20 px taller), and the card list runs edge to edge, so the
  center's padding no longer adds to each card's own.

## [0.28.0] - 2026-11-27

### Changed

- Notification center cards are built by the same code as the popups: each has its own style,
  preset, hidden parts (`hide:`), picture sizes, icon and urgency colors, so a notification looks
  the same in the center as on screen. History entries get the rules applied again to draw them.
  The center keeps its close button and its three-line body until `e`.

### Removed

- The style key `center-card` (the background of center cards): they now take their own style.

## [0.27.0] - 2026-11-27

### Added

- Live style tuning: open popups take the new look as soon as the config is saved (their rules are
  applied again to what they were sent; their timers, text and actions stay and `run:` does not
  fire again), the center follows, and editing a preset in `~/.config/notifyd/presets/` reloads too.
- A config that does not load is shown as a notification that stays until it is fixed (the last
  good config stays in use), and the next good save says "config reloaded".

## [0.26.0] - 2026-11-27

### Added

- `?` or `Ctrl+/` in the notification center shows a small window listing every key and what it
  does (built from the same table the keys use); any key closes it.

## [0.25.2] - 2026-11-27

### Fixed

- j/k in the notification center no longer stop at the first of several history cards that share
  an id (a sender that reuses `replaces_id`, such as a wallpaper script sending 500 each time, has
  many). The center now tells history cards apart by id and closing time, so `d` forgets that one
  card instead of every entry with the id, a click brings back the card clicked, and each keeps its
  own thumbnail.

## [0.25.1] - 2026-11-27

### Fixed

- The timeout bar is drawn at exactly its `height` (default now 2 px) in its `color` (default now
  cyan, `#00d7d7`): it was a GtkProgressBar, which kept the theme's 6 px minimum whatever the
  style said. Set it with `style: {timeout-bar: {color, background, height}}`.
- docs/config.md lists every style key, including `timeout-bar`, `count`, `button.on`, `accent`,
  `markup-error`, `center-card` and `center-selected`, and the widget classes raw `css` can target.

## [0.25.0] - 2026-11-27

### Added

- `center.group: true` groups the center's history by app, newest app first: a header with the app
  name and count, the newest card under it until the header is clicked, and a × that forgets the
  whole group. Open notifications stay a flat list above.

## [0.24.0] - 2026-11-27

### Added

- `center.buttons: [{label, run, state}]`: a row of buttons under the center's volume slider. A
  click runs `run`; a button with `state` shows as on (style key `button.on`) while that command
  exits 0, checked without waiting when the center opens and shortly after each click.

## [0.23.0] - 2026-11-27

### Added

- `center.mpris-ignore: [firefox, chromium]`: the now-playing row passes over those players (by
  the name after `org.mpris.MediaPlayer2.`, any case), so a browser tab does not take it.

## [0.22.0] - 2026-11-27

### Added

- `indicate-waiting` (on by default): while notifications wait for room (`max-visible`, or no space
  left on screen), the last popup of the stack shows `+N` in its header.

## [0.21.0] - 2026-11-27

### Added

- `timeout-bar: true` (off by default; also in a rule): a thin bar along the bottom of a popup
  drains as its timer runs and stops while it is hovered. The style key
  `timeout-bar: {color, background, height}` sets its look.

## [0.20.0] - 2026-11-27

### Added

- Hovering a popup whose body `body.max-lines` cut shows all of it (the stack makes room); it
  shrinks back when the pointer leaves. In the center, `e` shows the whole body of the selected
  card, or cuts it back to three lines.

### Fixed

- `body.max-lines` (and the center's three lines) now cap bodies made of many short lines too:
  Pango counts its line limit per paragraph, so ten one-line paragraphs all showed.

## [0.19.1] - 2026-11-27

### Fixed

- Icons and images are sharp on HiDPI screens (`GDK_SCALE=2`, or a monitor with a scale factor):
  they are loaded at the scale factor and drawn at it, in popups, center cards and the
  now-playing row, instead of being drawn at their pixel size. At scale 1 nothing changes.

## [0.19.0] - 2026-11-27

### Added

- Symbolic icons (`*-symbolic`) are drawn in the card's text color, in the popup and on center
  cards, so a dark glyph no longer vanishes on a dark card; an icon name the theme lacks falls back
  to a shorter one (`audio-volume-high-foo` finds `audio-volume-high`).

## [0.18.3] - 2026-11-26

### Fixed

- The open notification center no longer blocks the daemon on media players and pactl: players
  are found and read with async D-Bus calls and followed through their signals (a hung player, or
  one stuck on a synchronous Notify, used to freeze popups for a second per player on every
  change), and the volume is read without waiting for pactl; the slider follows as the answer
  comes in.

## [0.18.2] - 2026-11-26

### Fixed

- The generated CSS no longer grows until a reload: styles no open window uses (dunst color hints
  give each notification its own) are pruned once a few have gathered, instead of each one adding
  to the provider every window is restyled from.

## [0.18.1] - 2026-11-26

### Fixed

- docs/config.md and the man page now list every key a rule cannot set (`position`, `max-visible`,
  `log`, `click`, `center`, `lock`, `rules`); the man page said a rule takes any of them.

## [0.18.0] - 2026-11-26

### Added

- `ignore-close: true` (usually in a rule) keeps a notification open when its app closes it
  (CloseNotification), until it expires or you close it; `ctl close` and clicks still close it.
  `notifyd import dunst` carries `ignore_dbusclose` over, globally and per rule.

## [0.17.0] - 2026-11-26

### Added

- The `sound` capability is advertised when a sound player is installed (sound-file, sound-name and
  suppress-sound are handled), so clients that check for it do not play their own sound as well.
- The spec 1.2 `ActivationToken` signal is sent before `ActionInvoked`, with an X11
  startup-notification id, so an app can raise its window when one of its actions is chosen.

## [0.16.1] - 2026-11-26

### Fixed

- HTML `<p>` and `<div>` from web apps no longer make the whole text show as typed: a closing one
  becomes a line break and an opening one goes. Other unknown tags still show as typed, flagged.

## [0.16.0] - 2026-11-26

### Added

- `lock.pause: true` holds every notification back while the screen is locked (critical ones too,
  since popups can stack above an X locker) and shows them on unlock, unless do not disturb is on.
  Locked means logind's `LockedHint` for the session, or one of `lock.processes` running
  (default i3lock, xsecurelock, slock, betterlockscreen), checked every 2 s. It is separate from
  do not disturb: unlocking never turns that off. `ctl status` shows `locked`.

## [0.15.0] - 2026-11-26

### Added

- `fullscreen: delay` (in the config or a rule): while the focused window covers the stack's
  monitor (a video, a game), non-critical notifications wait and show, in order, when it ends;
  `ctl list` shows them as `fullscreen`. The default stays `show`. Rules can also
  `match: {fullscreen: true}`. `notifyd import dunst` carries `fullscreen` over (`pushback` becomes
  `show`, since an override-redirect popup cannot go under a fullscreen window).

### Fixed

- `notifyd import` wrote an invalid config when every top-level value was a plain value (a flow
  mapping followed by `rules:`).

## [0.14.0] - 2026-11-26

### Added

- A notification with no `app_icon` (Electron and browser apps send none) shows the icon of its
  `desktop-entry` hint's `.desktop` file, in the popup and on its center card; the entry name is
  also tried in lowercase.

## [0.13.6] - 2026-11-26

### Fixed

- Remote cover art keeps to its 3 s limit for the whole download: a server that sends a byte now
  and then could hold the download thread for minutes, since the timeout applied to each read. (A
  server that stalls while sending its headers is still bounded per read only.)
- The art cache keeps the 200 most recently used covers instead of the most recently downloaded:
  a cache hit counts as use.

## [0.13.5] - 2026-11-26

### Fixed

- A rule's `fade.out` is used when its notification closes (only the global one was), and a close
  during the fade-in fades out from where it is instead of two fades fighting over the window; the
  fade-in no longer touches a window that closed without a fade-out.

## [0.13.4] - 2026-11-26

### Fixed

- `notifyd send -w` (and `send` with actions) no longer waits forever when the daemon dies or is
  replaced before the notification closes: it prints "the notification daemon went away" and exits
  1. It also only listens to the daemon that owns the bus name, not to look-alike signals from
  other clients.

## [0.13.3] - 2026-11-26

### Fixed

- `ctl action ID KEY` with a key the notification never offered (a typo) no longer signals the app
  and closes the notification: it does nothing and exits 1.

## [0.13.2] - 2026-11-26

### Fixed

- `ctl preview` no longer runs the `run:` commands, buttons and sounds of rules a sample happens to
  match (the music sample matched song rules), and its samples no longer land in the history.

## [0.13.1] - 2026-11-26

### Fixed

- Leading and trailing newlines and spaces in a summary or body no longer draw blank lines; blank
  lines inside the text stay.

## [0.13.0] - 2026-11-26

### Added

- History entries keep the app icon, the image path, the markup mode and the sender, and an image
  sent as image-data is kept as a 64 px thumbnail in `$XDG_CACHE_HOME/notifyd/thumbs/` (0600,
  removed with its entry). Center cards show the picture and render in the markup mode the popup
  used.

### Changed

- `ctl pop` (and Enter or a click in the center) brings a notification back with its icon, image
  and sender, so sender rules match it again; rules still style it, but their `run:` commands and
  sounds do not fire a second time.

## [0.12.9] - 2026-11-26

### Fixed

- Popups no longer run off the screen: a notification whose window would not fit in the monitor's
  work area below (or above) the ones on screen waits, like one past `max-visible`, and shows when
  room frees up, oldest first. The first one on screen always shows. A window that grows on an
  update can still reach past the edge.

### Added

- `title.max-lines` (default `0`, no limit): longer summaries end in …, like `body.max-lines`.

## [0.12.8] - 2026-11-26

### Fixed

- A notification sent with the `replaces_id` of one that is already gone keeps that id, as the
  spec says and dunst does, instead of getting a new one; scripts that send with a fixed id
  (`notify-send -r 100`) keep track of it. An id that was never issued still gets a new one, so it
  cannot collide with a later notification.

## [0.12.7] - 2026-11-26

### Fixed

- `history.jsonl` and `state.json` (which hold whole notification bodies, one-time codes among
  them) are created readable by you only (0600, their directory 0700) instead of by everyone under
  the default umask. Files made by an older version are tightened on their next write.

## [0.12.6] - 2026-11-26

### Fixed

- Closing a card in the notification center (its close button, or `d`) tells the sender the user
  dismissed it (reason 2) instead of reason 3, which the spec keeps for a sender closing its own.

## [0.12.5] - 2026-11-26

### Fixed

- Notifications held back by do-not-disturb are no longer lost when the daemon stops or restarts:
  the paused state and the held-back queue are kept in `state.json` (written as they change), and
  the next start is paused again with them held back, to show on resume. They get new ids (their
  old ones end with the daemon, so their senders hear reason 4, undefined); rules apply again, but
  `run:` commands do not run a second time; image-data hints are not kept.

## [0.12.4] - 2026-11-26

### Fixed

- A notification the renderer cannot draw no longer holds a `max-visible` slot forever with no
  timer: the error is logged, and the notification is closed (reason 4, undefined) into history
  so its sender hears about it. A failed update keeps the old window; a failed close still frees
  the slot.
- Numeric settings (`width`, `image.size`, `image.margin-right`, `icon.size`, `body.max-lines`,
  `position.monitor`, `position.gap`) are checked when the config loads, in rules too, instead of
  failing when a notification is drawn. An unreadable preset file is a config error, so the
  default preset is used instead of no window at all.

## [0.12.3] - 2026-11-26

### Fixed

- HTML entities Pango does not know (`&nbsp;`, `&hellip;`, `&mdash;`, `&copy;`, which browsers and
  chat apps send) no longer turn the whole text into escaped markup: they become their
  characters. An unknown one (`&foo;`) is shown as typed and the rest of the markup still renders.

## [0.12.2] - 2026-11-26

### Fixed

- A malformed `image-data` (or `icon_data`) hint can no longer crash the daemon. GdkPixbuf only
  checked the buffer against width x height x channels, so a sender with a large rowstride made it
  read past the buffer. The hint is now checked first (8 bits, 3 or 4 channels to match the alpha
  flag, at most 4096 px a side, a rowstride of at least one row, enough bytes for every row); a bad
  one is not drawn, with a `warn` log line, and the notification still shows.

## [0.12.1] - 2026-11-26

### Fixed

- `<a href>` links render as links instead of turning the whole text into escaped markup with a
  `markup error` mark: Pango does not know `<a>`, so the check now reads links as spans, while the
  label gets them as they are. A click opens http, https and mailto links with the default handler,
  refuses anything else (`file:` included) with a `warn` log line, and does not dismiss the
  notification. A bare `&` in an `href` is escaped.

## [0.12.0] - 2026-11-26

### Added

- Text that is not valid Pango markup is still shown as typed, with nothing stripped, but it is now
  flagged: a `markup error` mark in the popup's and the center card's header (its tooltip has
  Pango's reason; the style key `markup-error` sets its color), and a `warn` line in the event log.
- `center.toggle-key` (default `<Super>grave`): the key that hides the open center. While the center
  is open it holds the keyboard, so the window manager's own toggle binding for `notifyd ctl center`
  never fired and the center could not be closed with it. `''` turns it off.

### Fixed

- A bare `<` that cannot start a tag (`a < b`, `<3`) is escaped like a bare `&`, so the rest of
  the markup still renders instead of the whole text being shown as typed.

## [0.11.1] - 2026-11-25

### Fixed

- `notifyd.service` no longer names `org.freedesktop.Notifications` as its `BusName=` (it is
  `Type=simple` now). systemd lets only one loaded unit name a bus name, so with dunst's unit
  installed too, a daemon-reload could leave notifyd's unit unloadable ("Two services allocated
  for the same bus name"): it could not restart or be started by D-Bus activation. notifyd still
  takes the name itself, and D-Bus activation still starts the unit.

## [0.11.0] - 2026-11-22

### Added

- Rules match on who sent a notification: `match: {process: NAME}` and `match: {parent: NAME}`
  (exact, `/regex/` or a list, like the other fields), e.g. `{app: Spotify, process: spotify}`
  with `skip: true` drops the Spotify client's own song notifications and keeps musicman's.

## [0.10.0] - 2026-11-22

### Added

- Each notification records who sent it: the sending process's pid and name, its parent's name,
  and the `desktop-entry` hint, as `sender` in `ctl history --json`, `list --json` and
  `watch --json`, and as `via notify-send (musicman)` on `ctl watch` lines. Two senders using one
  app name (the Spotify client and musicman) can now be told apart.

## [0.9.0] - 2026-11-22

### Added

- The center's now-playing row shows cover art from http(s) URLs, such as Spotify's: downloaded
  in the background (3 s timeout, 2 MB at most), cached in `~/.cache/notifyd/art/` (the newest
  200), filled in without redrawing the center. `center.remote-art: false` keeps it local only.
  Notification images still never come from the network.

## [0.8.1] - 2026-11-22

### Changed

- `just install` also links the systemd user unit into `~/.config/systemd/user/` (it does not
  enable it).
- README: installing as a service is `notify-daemon use notifyd` (or enabling the unit by hand),
  and where its log is.

### Fixed

- The deadd and dunst presets' descriptions were cut at their first color (`#acf`, `#000811`),
  which YAML read as a comment; `notifyd presets` and `docs/presets.md` show them whole.

## [0.8.0] - 2026-11-22

### Added

- The notification center works from the keyboard: while open it takes the keyboard, `j`/`k` or
  the arrows move between cards (scrolling them into view, loading more past the last), `g`/`G` go
  to the first and last, `Enter` acts like a left click, `d`/`Delete` closes or forgets one, `C`
  clears, `p` toggles do not disturb, `m` picks the next mode, `space`/`n`/`N` control the player,
  `+`/`-` the volume, `Esc`/`q` close it. `center.keyboard: false` leaves the keyboard alone.
- Style key `center-selected`: the outline of the selected card.

### Fixed

- The center no longer waits up to a second to follow a change right after scrolling, while the
  scrollbar faded out.

## [0.7.1] - 2026-11-22

### Changed

- The notification center opens faster: the panel is kept between openings and rebuilt only after
  something changed (a notification, the mode, a player, the preset), and the history shows the
  newest `center.cards` (20) entries with a button for more. With 60 in the history, opening went
  from about 450 ms to 75 ms, or about 280 ms after a change.

### Fixed

- The now-playing title, artist and player lines stay on one line, cut with an ellipsis (full text
  in the tooltip), instead of wrapping mid-word in the narrow column.

## [0.7.0] - 2026-11-22

### Added

- The notification center has a volume row for the default output: a slider and a mute button,
  through `pactl` (PulseAudio or PipeWire); left out without it. `center.volume: false` hides it.
- The center's mode is a picker: `normal` and every mode a rule matches on by name
  (`match: {mode: NAME}`), plus the current one. `center.modes: false` shows it as text again.

### Fixed

- Opening a menu in the center (the mode picker) no longer hides it under `hide-on-leave`.
- A notification arriving while the volume slider is held waits to redraw the center until it
  is let go, instead of pulling the slider from under the pointer.
- The man page names the current version (it said 0.6.0 in 0.6.1); a test keeps them together.

## [0.6.1] - 2026-11-22

### Changed

- `examples/config.yaml`: images default to 60 px; the songs and wallpaper rules no longer set
  their own size (wallpaper thumbnails were 110 px).

## [0.6.0] - 2026-11-10

### Added

- `group-by` (e.g. in a rule for a chat app): a new notification with the same app (or summary,
  category, urgency) replaces the open one and is counted, mako-style.
- `notifyd ctl bar [--follow]`: a status line for polybar showing do not disturb, the mode and
  how many notifications are held back, updated live (`notifyd help ctl bar` has a module).
- The notification center shows what an MPRIS media player plays (MPD through mpDris, Spotify,
  browsers), with previous, play/pause and next (`center.mpris`).
- `docs/presets.md`: screenshots of every preset (`tools/gallery.sh` makes them).
- README: how to install it as a package next to the system's PyGObject.

### Fixed

- Critical notifications in the center use the preset's critical text color.

## [0.5.0] - 2026-11-10

### Added

- The notification center, as in deadd: a full-height panel with a do-not-disturb toggle, the
  mode, a clear button, the open notifications and the history. Click a closed one to show it
  again, × to forget it. `notifyd ctl center [toggle|show|hide]`, and SIGUSR1 toggles it, so the
  i3 binding that toggled deadd's center keeps working.
- `notifyd ctl forget ID|--all` and `notifyd ctl history --pick` (fzf; enter shows it again).
- Notifications fade out when they close (`fade.out`, 150 ms): picom fades windows in but not
  translucent ones out. `fade.in` is there too, off by default.
- `tools/compliance.py` and `just compliance`: protocol checks run against notifyd, dunst and
  deadd side by side.

### Fixed

- Notification ids go on from the kept history after a restart, so `ctl pop` and `ctl forget`
  never confuse an old notification with a new one.

## [0.4.0] - 2026-11-10

### Added

- `buttons:` in a rule adds buttons that run commands (e.g. `playerctl next` on song
  notifications), and `run:` runs a command for every matching notification, shown or skipped,
  with the notification in `NOTIFYD_*` variables and as JSON on stdin.
- Sounds: the `sound-file`, `sound-name` and `suppress-sound` hints are played (paplay,
  canberra-gtk-play), and a rule's `sound:` sets or silences them.
- `idle-threshold`: notifications wait while you are away from the keyboard and mouse.
- `notifyd ctl pop [ID]` shows a closed notification again.
- `notifyd import dunst [--rc PATH]` converts a dunstrc, its rule sections included.

### Changed

- The mode set with `notifyd ctl mode` is kept across restarts.

## [0.3.0] - 2026-11-10

### Added

- Modes: `notifyd ctl mode dnd` (or any name), matched by rules with `match: {mode: dnd}`, e.g. to
  suppress all but critical notifications; `ctl status` shows the mode.
- Identical notifications (same app, summary, body and urgency) stack into one with a `×N` count
  instead of piling up (`stack-duplicates: false` turns it off).
- History survives restarts: `$XDG_STATE_HOME/notifyd/history.jsonl` (`history.persist: false`
  keeps it in memory only).
- `log.file`: the event log is also appended to a file, without colors.
- `notifyd ctl list [--json|--ids]` shows open notifications; `ctl close` and `ctl action` complete
  their ids in zsh, bash and fish.
- dunst's `fgcolor`, `bgcolor`, `frcolor` and `hlcolor` hints color a notification (rules can
  still override them).

### Fixed

- Notifications are placed again when the monitor layout changes (displayd, xrandr), and the stack
  stays on one monitor while it is shown instead of following the pointer with each new one.

## [0.2.0] - 2026-11-10

### Added

- `-h`/`--help` on every command, with descriptions and examples; `notifyd help [COMMAND...]`.
  `notifyd send` keeps `-h` for `--hint`, as notify-send does, so its help is `--help`.
- `notifyd version` and `-V`, besides `--version`.
- A man page, `notifyd(1)` (`share/man/man1/notifyd.1`; `just man` shows it).
- `notifyd completion zsh|bash|fish`: completion scripts for commands, options, choices, files
  and live preset names, generated from the command definitions so they stay current.
  `just install` now also links the man page and writes the completions.
- `notifyd presets --names`.

## [0.1.0] - 2026-11-10

### Added

- `notifyd daemon`: a freedesktop notification server (spec 1.2) for X11. Replacing by id keeps
  the id, `x-dunst-stack-tag` and `x-canonical-private-synchronous` replace by tag, `value` draws a
  progress bar, actions become buttons, and hovering a notification stops its clock.
- deadd's look as the default preset (black card at 0.8, no frame, `#acf` text, shadow left to
  the compositor), plus dunst, minimal, card, tokyonight and high-contrast presets. Presets are
  YAML files; your own go in `~/.config/notifyd/presets/`.
- A YAML config in `~/.config/notifyd/config.yaml`, reloaded when it changes. Rules match on app,
  summary, body, category, urgency, hints and more (exact, list or `/regex/`), and can change the
  timeout (over what the sender asked for), style, preset, image, icon, hidden parts and text, or
  suppress a notification. `notifyd rules` shows what a notification would get.
- Full Pango markup in notifications, with named styles from the preset
  (`<span class="accent">`), and plain-text fallbacks for broken markup.
- A colored, aligned event log of everything the daemon does, or JSON lines; `notifyd ctl watch`
  streams it from a running daemon.
- `notifyd send`: notify-send's flags plus `--replace-name`, `--tag`, `--image`, `--progress` and
  `--close`; with actions it prints the one chosen.
- `notifyd ctl`: status, history, close, action, close-all, pause/resume/toggle, reload, preset,
  preview and watch.
- `notifyd presets [--pick]`: list presets, or pick one in fzf with a live preview.
- `notifyd import deadd`: converts deadd.yml and deadd.css, reporting what has no equivalent.
- `examples/config.yaml` (this desktop's deadd settings with 12 s song and wallpaper
  notifications), `docs/config.md`, a systemd user unit and a Justfile.
- Research notes on notification daemons and on how musicman, backdrop and displayd notify
  (`docs/research.md`), and the design (`docs/design.md`).
