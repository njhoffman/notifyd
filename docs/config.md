# Configuration

`~/.config/notifyd/config.yaml` (or `notifyd daemon -c PATH`). Every key is optional; an empty or
missing file gives the deadd look. The daemon reloads the file when it changes, and when a preset in
`~/.config/notifyd/presets/` does (or on SIGHUP, or `notifyd ctl reload`): open popups and the
notification center take the new look at once, so styles can be tuned with them on screen (their
timers, text and actions stay; `run:` does not fire again). A broken file is shown as a notification
that stays until it is fixed, and the old config is kept. `notifyd check` validates it.

`notifyd import deadd -o config` writes it from `~/.config/deadd/deadd.yml` and `deadd.css`;
`notifyd import dunst` converts a dunstrc (rule sections included) on top of the dunst preset.

`include` reads other files first, for a config several machines share with a part of its own on each:

```yaml
include: [common.yaml, ~/.config/notifyd-local.yaml]   # or one file; relative to this one
width: 400                                             # on top of what they set
```

A later file goes on top of an earlier one, and this one on top of them all, key by key; `rules` are joined in
that order (this file's last, so they win), other lists are replaced. An included file may include others; one met
twice counts once, and a file that includes itself is an error. A missing one is a warning. `notifyd check`
names the file of each problem, and the daemon reloads when any of them changes (or a missing one appears).

## Keys

| Key | Default | Meaning |
|---|---|---|
| `preset` | `deadd` | style preset (`notifyd presets` lists them) |
| `style` | `{}` | preset keys to override (see Styles) |
| `width` | `350` | px |
| `height` | none | px, at least; body text past it is cut (hovering shows it) |
| `max-width` / `max-height` | none | instead of `width` / `height`: as large as the content, up to this many px; body text past it is cut. Of `width` and `max-width` (and the heights) the one set last counts: the config, then the sender's flags, then each rule; both in one place: the maximum. A popup whose title, picture and buttons need more height gets it |
| `timeout` | `8s` | `8000`, `8s`, `1500ms`, `2m`, `1h`, `2d`, `1w`, `never`; or `auto`: by how much there is to read, 3 s and 60 ms for each character of the title and body, from 4 s to 30 s (also in a rule; a sender's own time still wins over the one at the top) |
| `timeout-critical` | `never` | for critical notifications no rule gives a timeout |
| `max-visible` | `6` | more wait until one closes (`0`: no limit), in each stack (a rule's `position` makes another); one that would not fit in the monitor's work area waits too (oldest first), except the first on screen |
| `indicate-waiting` | `true` | the last popup of each stack shows `+N` while N wait for room in it (`max-visible`, or no space on screen); daemon-wide |
| `rate-limit` | none | flood control: `{count: 5, per: 10s}`. Past `count` new notifications from one app within `per`, the rest fold into one card that counts them (`×N`, as `group-by` does) until the app calms down; each one it stood for stays in the history (closed: flood). Updates of a card (replaces-id, stack tag) do not count. A card that turned critical takes only critical ones; lesser ones fold into another. In a rule it limits what the rule matches |
| `group-by` | `[]` | e.g. `[app]`: a new notification with the same values replaces the open one, shown `×N` (fields: app, summary, category, urgency; a critical one is replaced only by a critical one; set it in a rule to group one app only) |
| `stack-duplicates` | `true` | an identical notification (app, summary, body, urgency) replaces the open one, shown `×N` |
| `position.anchor` | `top-right` | `top-`/`center-`/`bottom-` + `left`/`center`/`right`, or `center`, the middle of the monitor; a rule's `position` starts a stack of its own (see Rules) |
| `position.x` / `position.y` | none | pixels from the left and top of the monitor's work area, over the anchor; negative: from its right and bottom (the stack then grows upward). Kept on the monitor |
| `position.margin` | `[30, 5]` | `[vertical, horizontal]` from the anchored edges |
| `position.gap` | `10` | between notifications |
| `position.follow` | `mouse` | `mouse`: the monitor under the pointer; `focus`: the focused window's; `none`: `position.monitor` (also when no window has focus) |
| `position.monitor` | `0` | an index, or an output name as `xrandr` lists it (`DP-1`, any case), which stays put when the layout changes; an unknown name warns once and uses the primary monitor. `all` shows a popup on every monitor (then `follow` does not matter): closing or answering one closes them all, and pointing at one stops the clock of all. In a rule, say for critical ones, they go below a stack in the same corner. The center is still on one |
| `icon.size` / `icon.name` | `25` / - | app icon in the header; `name` replaces the sender's; with neither, the icon of the `desktop-entry` hint's `.desktop` file |
| `image.size` / `image.path` / `image.margin-right` | `75` / - / `0` | the picture on the left; a one-color icon the card would hide (a black one on a dark card, as Android apps send through KDE Connect) is drawn in the text color |
| `image.wrap` | `false` | body lines under the picture use the card's full width: a line number (the title is line 1, then each body line; `4` puts line 4 and the rest under it), or `auto`, the lines that start below the picture's bottom. Whole lines move: one that starts beside the picture stays there. The last-line row (`--body-end`) and the progress bar follow the lines under it, and `body.max-lines` and hovering act on them. A sender asks with `x-notifyd-wrap` (`notifyd-send --wrap`); a rule's wins |
| `title.max-lines` / `body.max-lines` | `0` / `6` | longer summaries and bodies end in … (`0`: no limit), counting both wrapped lines and line breaks; hovering a popup (moving the pointer on it) shows its whole body (with action buttons, moving it on the text: over the buttons the popup keeps its size, so they stay put), and `e` does on the selected center card |
| `time-format` | `%H:%M` | how times are written on popups and in the center, as strftime: `'%I:%M %p'` for 02:30 PM |
| `center.sliders` | `[]` | sliders of your own under the volume and brightness: `[{label, get, set, min, max, icon}]`. `get` prints the value when the center opens (no row while it fails), `set` gets the new one in `$NOTIFYD_VALUE`; both run with `sh`, one at a time, stopped after 10 s, and a drag sends only its last value. `min` and `max` default to 0 and 100. See below for a monitor's brightness |
| `center.time-format` | none | the same for the center's cards only; `relative` writes how long ago each came (`5 min ago`) |
| `markup` | `full` | `full` (Pango), `strip` (text only), `plain` (tags shown as typed) |
| `snooze-default` | `10m` | how long `ctl snooze ID` and the center's `z` snooze for. Not settable in a rule |
| `schedule` | `[]` | windows of the week that start do not disturb or a mode, e.g. `[{pause: true, from: '22:00', to: '07:00', days: weekdays}, {mode: focus, from: '09:00', to: '12:00', days: [mon-wed, fri]}]`. Each entry gives `pause: true` or `mode: NAME`, `from` and `to` (quote them: `'07:00'`; a `to` at or before `from` ends the next day) and optionally `days` (the days it opens on: `mon`..`sun`, ranges such as `mon-fri` or `fri-mon`, `weekdays`, `weekends`; default every day). When a window opens, the daemon starts a pause or mode that ends with it, the same as `ctl pause --for` or `ctl mode NAME --for`; it does so once per opening, so a `ctl resume` or a mode switch by hand inside the window holds until the next one, also across a restart. A daemon started inside a window starts it for the time left. A pause or mode already on with no end is left alone; a timed one that would end sooner runs on to the window's end. Not settable in a rule |
| `lock.pause` / `lock.processes` | `false` / `[i3lock, xsecurelock, slock, betterlockscreen]` | `pause: true` holds every notification back (critical ones too: popups can stack above an X locker) while the screen is locked, and takes the popups on screen and the center off it until it is unlocked, checked every 2 s: logind's `LockedHint` for this session, or one of `processes` running; unlocking shows them, unless do not disturb is on. `ctl status` shows `locked`. Not settable in a rule |
| `timeout-bar` | `false` | `true` (also in a rule): a thin bar along the bottom of the popup drains as its timer runs and stops while it is hovered; its look is the style key `timeout-bar: {color, background, height}` (default cyan `#00d7d7`, transparent background, 2 px; drawn at exactly that height, whatever the GTK theme), e.g. `style: {timeout-bar: {color: '#ff8800', height: 3}}` |
| `on-expire` | `close` | `hide` (also in a rule): when its time is up the popup goes, but the notification stays open in the center, so its buttons, reply field and links still work. It counts as missed; an update shows it again. The newest 50 are kept, for up to 24 hours (and 64 MB of pictures), then the oldest close; its sender hears that it closed only then, so `notify-send --wait` waits on. Not for transient ones, ones kept out of the history, or ones shown again from it |
| `ignore-close` | `false` | `true` (usually in a rule): the app closing its own notification (CloseNotification) is ignored, so it stays until it expires or you close it (dunst's `ignore_dbusclose`) |
| `fullscreen` | `show` | `delay`: while the focused window covers the stack's monitor (a video, a game), notifications wait and show when it ends (critical ones always show); `match: {fullscreen: true}` matches on that state. dunst's `pushback` is not possible with override-redirect popups |
| `hide` | `[]` | any of `app-icon app-name time title body image actions progress` |
| `class` | - | extra CSS class on the card |
| `skip` | `false` | not shown; still logged and kept in history |
| `sound` | - | a sound file or freedesktop sound name played when shown; `false` silences (else the sender's `sound-file`/`sound-name` hints, unless `suppress-sound`) |
| `buttons` | `[]` | extra buttons that run commands: `[{label: Next, run: mpc next}]`. A popup draws at most 12 buttons of all kinds (`ctl action` has the rest), and cuts long labels when they would make it over twice as wide |
| `snooze-buttons` | `[]` | Snooze buttons on the popup, e.g. `[10m, 1h]`: the popup goes and comes back after that long, as itself (its sender's actions still work) |
| `actions.drop` | `[]` | the sender's actions to leave out, by key or label, as text or `/regex/i`: `actions: {drop: [settings, /^mute/i]}` drops Chromium's Settings button; a dropped action is not drawn and cannot be invoked |
| `copy-code` | `true` | a `Copy 123456` button when the summary or body holds a one-time code: 4-8 digits (or `123 456`, `G-123456`) near a word such as code, OTP, PIN, passcode or verification. It puts the code on the clipboard (and the primary selection) and dismisses the notification; the sender is not told. Found after `filter` runs; `false` in a rule turns it off |
| `copy-code-clear` | `1m` | how long a copied code stays: then the clipboard and the primary selection are cleared if they still hold it (what you copied since stays); `never` keeps it |
| `run` | - | a shell command run for each matching notification, shown or skipped |
| `idle-threshold` | `0` | notifications do not expire while you have been idle this long (`0`: off) |
| `history.size` / `history.keep` / `history.persist` | `100` / `true` / `true` | `size: 0` keeps none, and empties the file; `keep: false` in a rule keeps those out (a rule can set only `keep`; `size` and `persist` are daemon-wide, and `persist` takes effect at the next start); `persist` keeps it in `$XDG_STATE_HOME/notifyd/history.jsonl` (mode 0600, its directory 0700: it holds whole bodies). What is open when notifyd crashes is in the history at the next start (closed: crash), and critical ones show again, once; until they close, open notifications are kept in `open.json` beside it (not transient or `keep: false` ones). Entries keep the app icon, image path, markup mode and sender; an image sent as image-data is kept as a thumbnail (twice `image.size`, for HiDPI screens) in `$XDG_CACHE_HOME/notifyd/thumbs/` (removed with its entry), so center cards and `ctl pop` show it. `pop` styles it with the rules again but does not rerun their `run:` or sounds |
| `log.format` / `log.color` / `log.level` / `log.file` | `pretty` / `auto` / `info` / - | also `--log-format`, `--color`, `-v`/`-q`; `file` gets plain lines too |
| `center.width` / `side` / `hide-on-leave` / `mpris` / `volume` / `brightness` / `modes` / `cards` / `keyboard` / `remote-art` / `toggle-key` | `400` / `right` / `true` / `true` / `true` / `true` / `true` / `20` / `true` / `true` / `<Super><Control>grave` | the notification center (`notifyd ctl center`, SIGUSR1); `mpris` shows what a media player plays, with buttons (`center.mpris-ignore: [firefox, chromium]` passes over players by the name after `org.mpris.MediaPlayer2.`, so browser tabs do not take the row; of several the one that plays, then the one that changed last, is shown, and `⇄` or `P` goes to the next), and a bar of how far the track is, which seeks when dragged (for players that tell its length); `center.group: true` starts the center with the history grouped by app (the By app button, or `a`, switches until the next reload), newest app first, each group showing its newest card until its header is clicked (the header's × forgets the group; `cards` counts entries before grouping); `center.buttons: [{label, run, state, icon}]` adds a row of buttons under the volume (`icon`: a theme icon name such as `network-wireless-symbolic`, drawn before the label): a click runs `run` (sh -c, not waited for), and a button with `state` shows as on (style key `button.on`) while that command exits 0, checked when the center opens and after each click; `volume` a slider and mute for the default output (needs `pactl`, PulseAudio or PipeWire); `brightness` a slider for the screen backlight, shown only when `brightnessctl` finds one (laptops; never below 1%); `modes` a picker of `normal` and the modes rules match on by name; `cards` how many history entries it shows before a "show more" button; `keyboard` grabs the keyboard while it is open (keys below); `remote-art` downloads a player's http(s) cover art for the now-playing row (3 s, 2 MB at most, cached in `~/.cache/notifyd/art`; notification images never come from the network); `toggle-key` (a GTK accelerator, `''` for none) hides it: the key your window manager binds to `notifyd ctl center` never reaches it while the center holds the keyboard |
| `fade.in` / `fade.out` | `0` / `150ms` | opacity fades; picom fades windows in but not translucent ones out |
| `click.left` / `middle` / `right` | `dismiss` / `dismiss-all` / `default-action` | `default-action`: the sender's default, else the first button that is not notifyd's own Snooze or Copy, else it closes. Or `hide` (it and its updates leave the screen but stay open, see `ctl hide`), `hide-app` (its app's new ones too), `none`, or `exec: CMD` (runs CMD, see below, and dismisses) |
| `rules` | `[]` | see Rules |

A slider for the brightness of a monitor without a backlight, through `ddcutil` (your user needs access to
`/dev/i2c-*`):

```yaml
center:
  sliders:
    - label: Monitor
      icon: display-brightness-symbolic
      get: ddcutil getvcp 10 --brief | cut -d' ' -f4
      set: ddcutil setvcp 10 $NOTIFYD_VALUE
```

## Rules

Each rule has an optional `name`, a `match`, and any of the keys above except the daemon-wide ones
(`max-visible`, `indicate-waiting`, `log`, `center`, `lock`, `rules`), which a
rule refuses as unknown. Rules apply in order; each sees what earlier rules rewrote,
and later ones override earlier ones. A rule's `timeout` wins over the one the sender asked for.

A rule's `position` (any of `anchor`, `x`, `y`, `margin`, `gap`, `follow`, `monitor`, on top of the config's)
puts what it matches in a stack of its own, laid out from its own anchor with its own `max-visible`
room and `+N`, so a volume bar can sit at the bottom center while chat stacks at the top right:

```yaml
rules:
  - match: { app: Volume }
    position: { anchor: bottom-center, margin: 80 }
```

```yaml
rules:
  - name: songs
    match: { app: [musicman, MPD, Spotify] }
    timeout: 12s
    hide: [app-icon, app-name]
    image: { size: 60 }

  - name: battery
    match: { summary: '/(?P<pct>\d+)% battery/i' }
    urgency: critical
    summary: 'Battery at {pct}%'

  - name: do-not-disturb                  # notifyd ctl mode dnd / notifyd ctl mode normal
    match: { mode: dnd, urgency: [low, normal] }
    skip: true

  - match: { app: chatty, hint: { x-account: work } }
    preset: card
    style: { background: 'rgba(30, 0, 40, 0.9)' }
```

`match` fields: `app`, `summary`, `body`, `icon`, `category`, `desktop-entry`, `stack-tag`,
`urgency` (`low`/`normal`/`critical`), `mode` (set with `notifyd ctl mode NAME`; `normal` by
default), `process` and `parent` (the sending process and its parent, as `ctl watch` shows them
after `via`; process names are cut to 15 characters), `fullscreen` (`true` when the focused window was
fullscreen as it arrived) and `hint: {name: value}`. A value is an exact string,
`/regex/` (`/regex/i` ignores case; searched, not anchored), or a list of those (any matches).
`not: {...}` takes the same fields and leaves out what matches all of them: `match: {not: {app: [discord,
slack]}}` is every app but those two, `match: {mode: focus, not: {urgency: critical}}` all but the critical ones.

A switch of the mode counts for open notifications too: they get their look from its rules, and those it
skips are hidden: still open (in the center), their time running on, and back on screen when the mode ends.

Rewrites: `summary`, `body`, `app` are templates with `{summary}`, `{body}`, `{app}`, `{category}`,
`{urgency}` and the regex's named groups; `urgency` sets the urgency; `stack-tag` makes notifications
replace each other; `group` is a template for what the center's By app view groups it by in place of the
app, such as each site of a browser:

```yaml
  - match: { app: Chromium, body: '/^<a href="[^"]*">(?P<site>[^<]+)</' }
    group: '{site}'
```

`notifyd rules --app MPD --summary x` shows what a notification would get
(`--id ID`: one that came, open or in the history; also `--mode`, `--process`, `--category`, ...), with the
running daemon's mode and `ctl rule` switches unless `-c` names a config.

Turning rules on and off: `enabled: false` starts a rule off, and `notifyd ctl rule NAME on|off|toggle`
turns every rule with that name on or off in the running daemon (open notifications take their new
look; their timers stay). That choice is kept in the state file across restarts and reloads, until it
is set back to what the config says or the rule leaves the config. `notifyd ctl rule` lists each name
with on or off, `ctl status` shows `rules_off`. A rule without a `name` is named after its `match.app`,
else `ruleN` by its place in the list, which changes as rules move: give a rule you toggle a `name`
(quote names YAML reads as booleans: `name: 'off'`).

Commands from `run` and `buttons` run with `sh` in the background, with `NOTIFYD_ID`, `NOTIFYD_APP`,
`NOTIFYD_SUMMARY`, `NOTIFYD_BODY`, `NOTIFYD_URGENCY`, `NOTIFYD_CATEGORY`, `NOTIFYD_ICON`,
`NOTIFYD_STACK_TAG` and `NOTIFYD_RULES` set, and the notification as JSON on stdin. A failing
command is logged with its last line of stderr.

`run` runs when a notification arrives; `run-on` picks the events: any of `receive` (the default),
`action` (one of its actions is invoked: `NOTIFYD_ACTION` is its key) and `close` (it closes:
`NOTIFYD_CLOSE_REASON` is `expired`, `dismissed`, `closed` or `undefined`; one replaced by a newer
notification does not count). `NOTIFYD_EVENT` says which. A click can run a command too:
`click.middle: 'exec: CMD'` runs CMD with the same variables (`NOTIFYD_EVENT=click`, `NOTIFYD_BUTTON`)
and dismisses the notification.

A rule's `filter` command can rewrite a notification before it shows. It gets the same variables
(`NOTIFYD_EVENT=filter`) and JSON, and prints a JSON object with any of `summary`, `body`, `icon`,
`urgency` (`low`, `normal`, `critical` or 0-2), `progress` (0-100, `null` drops the bar), `hints`
(merged into the sent ones) and `skip` (`true`: not shown). The notification waits for it, up to
`filter-timeout` (default `500ms`; the D-Bus reply and other notifications never wait); no output
leaves it as it is, and a failure, a timeout or output that is not an object shows it unchanged with a
warning. The rules are not matched again on what it prints, and `run` sees the filtered notification.
What it prints does count for replacing: a new notification that has another's stack tag, group or text now
closes that one and takes its place.

At most 32 rule commands (`run`) and filters run at once, so a flood cannot use up the machine's
processes: past that a `run` is skipped (one warning for the run of them) and a filter counts as
failed, until one ends. Buttons and `click` commands are always run. A notification that `rate-limit`
folds into its app's flood card does not run `receive` again: the card ran it.

```yaml
rules:
  - match: { app: Signal }
    filter: ~/bin/signal-tidy     # e.g. {"body": "...", "urgency": "low"}
    filter-timeout: 300ms
```

```yaml
click: { middle: 'exec: printf %s "$NOTIFYD_BODY" | xclip -selection clipboard' }
rules:
  - match: { app: Slack }
    run: ~/bin/slack-log      # NOTIFYD_EVENT: receive, action or close
    run-on: [receive, action, close]
```

```yaml
rules:
  - match: { app: [MPD, Spotify] }
    buttons:
      - { label: Next, run: playerctl next }
      - { label: Pause, run: playerctl play-pause }
  - match: { app: /chat/i }
    run: 'jq -c . >> ~/.local/state/chat-notifications.jsonl'
```

## Styles

A preset is `description` + `style`; bundled ones are in `src/notifyd/presets/`, and a file in
`~/.config/notifyd/presets/NAME.yaml` adds or shadows one. Style keys:

```yaml
style:
  font-family: Iosevka Term
  font-size: 13pt
  background: 'rgba(0, 0, 0, 0.8)'   # quote rgba(...) inside { } mappings
  foreground: '#acf'
  radius: 0
  border-width: 0
  border-color: '#3B9Cd7'
  padding: [10, 15]                  # [vertical, horizontal]
  spacing: 4                         # between header, content, actions
  title: { size: 16px, weight: bold, color: '#fff', style: italic, family: Sans }
  title-end: { size: 12px, color: '#888', opacity: 1 }   # the x-notifyd-title-end hint (see Markup)
  body: { ... }  appname: { ... }  time: { ... }  count: { ... }   # each part also takes opacity
  image-caption: { size: 12px }      # the x-notifyd-image-caption hint, under the picture (see Markup)
  body: { line-spacing: 2 }          # px between the body's lines (wrapped ones too)
  low: { background: ..., foreground: ..., border-color: ... }   # also normal, critical
  progress: { color: '#acf', background: '...', height: 6, radius: 3 }   # the value hint's bar
  progress: { fill: gradient, colors: ['#9ece6a', '#f7768e'], animation: shimmer }   # see Progress bars
  timeout-bar: { color: '#00d7d7', background: transparent, height: 2 }   # with timeout-bar: true
  button: { background: ..., foreground: ..., hover: ..., radius: 3, on: ..., padding: [1, 6], size: 90% }   # on: a center button whose state is on; size: its label's font size
  accent: '#7aa2f7'                  # on-color of center buttons when button.on is not set
  markup-error: '#e0af68'            # the "markup error" mark
  center-selected: 'rgba(255, 255, 255, 0.45)'   # outline of the keyboard-selected card
  center-unread: '#00d7d7'      # edge of the cards missed since the center was last opened (transparent: none)
  classes:                           # named styles for notification text, see Markup
    accent: { foreground: '#7aa2f7', weight: bold }
  css: '& .title { letter-spacing: 1px; }'   # raw GTK CSS; & is this style's scope
```

### Progress bars

`progress.fill` is `solid` (default), `gradient` or `striped`, and `progress.animation` is `none`
(default), `shimmer` (a light band sweeps across), `flow` (diagonal stripes move along; a solid or
gradient fill gets faint ones) or `pulse` (the fill breathes). They combine freely:

| Key | Values |
|---|---|
| `fill: gradient` + `colors: [A, B, ...]` | the colors spread over the whole trough, so the fill shows as much of them as it covers (green to red reads as a level); fewer than two colors is solid |
| `fill: striped` | `color` with lighter diagonal stripes |
| `animation` | runs on popups while the value is between 0 and 100; center cards, empty and full bars stay still. Its phase comes from the clock, so an update every second does not restart it |

A sender's `--highlight` (dunst's `hlcolor`) recolors the bar and keeps its fill and animation (a
striped bar stays striped, in that color; a gradient becomes that one color). A list of colors in the hint, as
dunst takes, is a gradient over them: `-h "variant:hlcolor:['#9ece6a', '#f7768e']"`. A rule's own `colors` or
`color` still wins over it. A plain bar (solid, no animation) is GTK's own and `css` reaches it as
`progressbar trough` / `progressbar progress`; any other is drawn by notifyd (class `.styled-progress`,
plus `.fill-NAME` and `.animation-NAME` while it moves) and follows only these keys. An unknown `fill`
or `animation` is logged once as a `warn` line and drawn as if unset (`notifyd check` flags it in the
config). `tools/demo.sh --section progress` shows each.

For anything else, `css` can target the widgets' classes: `.title`, `.title-row`, `.title-end`, `.body`, `.appname`, `.time`,
`.count`, `.waiting` (the `+N`), `.markup-error`, `.image`, `.image-caption`, `.appicon`, and in the center
`.center-card`, `.center-group`, `.center-button`, `.center-more`.

The shadow comes from the compositor. The windows are named `notifyd`, class `Notifyd`, so picom
rules can target them (picom's `! name~=''` shadow exclusion does not hit them).

An icon or picture that does not load (no such file, not an image, an icon name the theme lacks) is
logged as a `warn` line once per name or path per run, with close names for a misspelled icon;
`notifyd check` flags `icon.name` and `image.path` settings that would not draw. `notifyd icons
[PATTERN]` lists the current icon theme's names with their context, and `notifyd icons --pick`
browses them in fzf, drawing each in the preview (chafa) and in a popup as you move.

`notifyd ctl preview [PRESET]` shows sample notifications in a preset; `notifyd ctl preset NAME`
switches until the next reload; `notifyd presets --pick` does both from fzf as you move. `just preview`
(`tools/preview.sh`) shows every preset side by side on private daemons, one sample card each, and
`just preview --each` one at a time; `docs/presets.md` has screenshots and each preset's source.

## Markup

A summary is cut at 1000 characters and a body at 16,000 or 500 lines, with a warning in the log: longer text
holds up every other notification while it is laid out.

Summary and body take Pango markup: `<b> <i> <u> <s> <tt> <sub> <sup> <small> <big> <a href>` and
`<span foreground= background= size= weight= alpha= ...>`. A span can use a preset's named styles,
so senders don't hard-code colors. A link is `<a href="..." [title="..."]>` (lowercase, not
nested); clicking it opens http, https and mailto links with the default handler (anything else,
such as `file:`, is refused with a `warn` log line) and does not dismiss the notification. A link
`<a href="action:KEY">` invokes the notification's own action KEY instead, as its button would
(`default` too, which has no button): the sender gets `ActionInvoked`, and a card in the center
that has already closed does nothing. An action link is drawn as the sender styled its text (no link
color, no underline; the pointer turns into a hand over it), so a tag or word can be the thing to click:

```
notifyd send 'Song' '<b>Artist</b> · Album
<span class="tag">indie</span> <span class="muted">late night</span>'
```

The hint `x-notifyd-title-end` (a string, Pango markup) is drawn at the right end of the title's
line: a rating, a count, a state. It is cut only past half the popup's width; the title is cut when `title.max-lines` caps
it. By default it is plainer and dimmer than the title (normal weight and style, 85% size, opacity
0.65), and the `title-end` style key changes that. Hiding `title` hides it too; daemons that do not
know it ignore it:

```
notifyd send -h 'string:x-notifyd-title-end:<span foreground="#ff8fc7">♥</span> 4.5' 'Song' 'Artist'
```

`x-notifyd-body-end` (`--body-end`) does the same on the last line of the body, for a time left or a size: that
line is cut in the middle when it is too long.

`x-notifyd-image-caption` (`--image-caption`) is drawn centered under the picture, cut to the picture's width: the
picture's colors, a name. Without a picture, or with `image` hidden, it is not shown. The `image-caption` style key
changes its look:

```
notifyd-send --image cover.png --image-caption '<span foreground="#2796a2">●</span> <span foreground="#b10bae">●</span>' 'Song'
```

A class takes Pango's span attributes (`foreground`, `background`, `weight`, `size`, `rise`, `line-height`,
...), with `-` for `_`. `line-height` makes a span's background taller along with its line, so it does
not keep wrapped tags apart; `body.line-spacing` (px) leaves a gap between the body's lines instead:

```yaml
rules:
  - match: { app: [MPD, Spotify, musicman] }
    style: { body: { line-spacing: 2 } }   # wrapped tags (span backgrounds) no longer touch
```

Every bundled preset has `accent`, `muted`, `good`, `warn`, `bad` and `tag`. `<br>` and a closing
`</p>` or `</div>` become a line break (an opening `<p>`/`<div>` goes), `<img>` its alt text, HTML entities Pango lacks (`&nbsp;`, `&hellip;`) become characters, an unknown one
(`&foo;`) and a bare `&` or `<` (one that cannot start a tag) are escaped, and markup that still does not parse is shown as
typed, tags and all: nothing is stripped. The popup and the center card then show a `markup error`
mark in the header (its tooltip has Pango's reason; the style key `markup-error` sets its color), and
the event log has a `warn` line for it.

## Sending

`notifyd-send` (or `notifyd send`) works with any notification daemon. It takes notify-send's flags
(`-a -u -t -i -n -c -e -h TYPE:NAME:VALUE -A [NAME=]Text -r -p -w -v`) and notify-send.py's
(`--replaces-id`, `--replaces-process NAME`, `--dontQuitOnAction`, `--close ID`, several values after
one `--hint` or `--action`, `\n` and `\t` in the summary and body). `--id-fd`, `--selected-action-fd` and
`--activation-token-fd` write each of these to an open descriptor of its own, for scripts that rather not
parse stdout. `-h` is `--hint`, as in
notify-send. With actions it waits, prints the key of the one chosen and exits;
`--dont-quit-on-action` keeps it waiting (and printing) until the notification closes.

A sender that keeps a notification up to date (a progress bar with a Stop button) splits sending from
waiting: `--no-wait` sends the actions and returns (`-p` prints the id), `--listen ID` sends nothing and
prints the key of each action chosen on ID (the first only, unless `--dont-quit-on-action`), and each
update replaces it with `--keep-actions`, so the buttons stay without being sent again:

```
long-job & job=$!
id=$(notifyd-send -p --no-wait -A stop=Stop 'Tests' 'starting')
[ "$(notifyd-send --listen "$id")" = stop ] && kill "$job" &
notifyd-send -r "$id" --keep-actions --progress 40 'Tests' '40 of 100'
```

`--listen` exits 1 at once when notifyd has no open notification with that id (other daemons cannot
be asked, so there it waits).

The size and place of one notification (notifyd only; a rule wins over these):

| Flag | Hint |
|---|---|
| `--width`, `--height`, `--max-width`, `--max-height PX` | `x-notifyd-width`, `-height`, `-max-width`, `-max-height` (int) |
| `--position WHERE` | `x-notifyd-position`: an anchor (`top-center`) or pixels `X,Y` (see `position.x`) |
| `--wrap LINE` | `x-notifyd-wrap` (string): `auto` or the first line under the picture (see `image.wrap`) |
| `--hide-parts LIST` | `x-notifyd-hide-parts`: parts to leave out besides `hide`'s, e.g. `app-name,time` |
| `--click-hide` | `x-notifyd-click-hide`: a left click hides it (`click.left: hide`) |

A replacement has the size, place and parts it asks for itself, so each update sends them again.

Flags for hints that otherwise take `-h TYPE:NAME:VALUE`:

| Flag | Hint |
|---|---|
| `--replace-name NAME` | replaces the last notification sent with NAME (ids in `$XDG_RUNTIME_DIR/notifyd/send-ids.json`) |
| `--tag TAG` | `x-dunst-stack-tag` |
| `--image PATH` | `image-path`: a file (sent as a `file://` URI), a URI or an icon name |
| `--progress N` | `value` |
| `--title-end MARKUP` | `x-notifyd-title-end` (see Markup) |
| `--body-end MARKUP` | `x-notifyd-body-end` (see Markup) |
| `--image-caption MARKUP` | `x-notifyd-image-caption` (see Markup) |
| `--desktop-entry NAME` | `desktop-entry` |
| `--sound-name NAME`, `--sound-file PATH`, `--suppress-sound` | `sound-name`, `sound-file`, `suppress-sound` |
| `--resident` | `resident`: stays open after an action |
| `--keep-actions` | `x-notifyd-keep-actions`: a replace that sends no actions keeps the old notification's (notifyd only) |
| `--action-icons` | `action-icons`: each action's key is an icon name, drawn as an icon button (its text is the tooltip) |
| `--fg`, `--bg`, `--frame`, `--highlight COLOR` | dunst's `fgcolor`, `bgcolor`, `frcolor`, `hlcolor` |

Inline reply: notifyd advertises `inline-reply` (KDE's extension, used by KDE Connect and chat apps). A
notification with an `inline-reply` action shows it as a button on the popup; the button opens the
center on that card, which has a text field (placeholder from `x-kde-reply-placeholder-text`, send
button from `x-kde-reply-submit-button-text`) with the keyboard. Enter or the send button emits
`NotificationReplied(id, text)` and dismisses it (unless resident); `Esc` leaves the field, `r` goes back
to it, and a draft survives the center being built again. A rule's `run-on: [action]` hook gets the text
as `NOTIFYD_REPLY`. `notifyd ctl reply ID TEXT` replies from a script.

deadd's control messages work too: a notification with the hint `deadd-notification-center` (true or 1) and a `type` of `pausePopups`, `unpausePopups`, `clearPopups`, `clearInCenter` (forget the history) or `reloadStyle` (reload the config) is carried out, logged, and never shown or kept, so scripts written for deadd keep working:
`notifyd-send -h int:deadd-notification-center:1 -h string:type:clearPopups x`.

`-h variant:NAME:TEXT` sends any GVariant (`-h 'variant:x-list:[1, 2]'`).
`notifyd-send --completion zsh|bash|fish` prints its completion script.

`tools/demo.sh` (`just demo`) sends a tour of all of this with `notifyd-send` to a private daemon
running `examples/demo.yaml`, whose rules are commented with the step each one shows.

## Control

`notifyd ctl status | list [--json|--ids] | history [-n N] [--json] | pop [ID] [--persistent] | forget ID|--all|--undo | center [toggle|show|hide] | close [ID] [--app X ...] | action [ID [KEY]] [--pick|--menu CMD] | reply ID TEXT |
close-all | pause [--for DUR] | resume | toggle [--for DUR] | mode [NAME] [--for DUR] | rule [NAME [on|off|toggle]] | inhibit [--reason TEXT] -- COMMAND ... | snooze ID [DURATION] | unsnooze [ID] | hide ID, hide --app NAME | unhide [ID, --app NAME] | reload | preset NAME | preview [PRESET] | watch [--json]`.
`action` without an id invokes the default action of the newest notification on screen that has one,
or exactly one action of its sender's (notifyd's own buttons and Copy do not count), for a key binding
(i3: `bindsym $mod+grave exec --no-startup-id notifyd ctl action --or-close`); it exits 1 when none has.
With `--or-close` only an action keyed `default` counts, never a lone button (it may be Stop), and when
none has one the newest on screen that never expires is dismissed instead (hidden, when a click hides it). `pop --persistent`
is the reverse (`bindsym $mod+Shift+grave exec --no-startup-id notifyd ctl pop --persistent`): the last
one that never expires you dismissed or hid shows again, then the one before it.
`action --pick` chooses among the actions of every open notification (or of one id) in fzf, and
`action --menu 'rofi -dmenu -p action'` in any dmenu-style picker, for a key binding with no terminal.
`list --json` gives each notification's `action_labels` (key to label).
`hide ID` takes a notification off the screen and leaves it open: updates and replacements of it stay hidden
too, its clock runs on, and one that turns critical shows. `hide --app NAME` hides an app's notifications and
those still to come (but critical ones); `ctl status` lists such apps, and `list --hidden` what is hidden. `--for 1h`
ends either on its own. Both outlast a restart of notifyd: a hidden notification comes back hidden, with its id. `unhide ID`, `unhide
--app NAME` or the center's Unhide buttons bring them back; `unhide` alone brings back everything. Asked for like
that they show although notifications are paused (not over the lock); at the end of a `--for` they wait for it.
`notifyd ctl inhibit -- obs` runs a command and holds notifications back (as `pause`) until it exits,
then shows what waited; several can overlap, a pause by hand outlasts them and a plain `resume` ends
them. `ctl status` lists them as `inhibited_by`.
`pause --for 1h` is do not disturb for an hour (it resumes on its own, also across a restart; a plain
`pause` or `resume` replaces it), and `mode focus --for 30m` switches back to the mode before it after
that. `close --app Slack --summary '/build/i'` closes every open notification (shown, waiting or held
back) whose fields all match, as rules match them (also `--body`, `--category`, `--urgency`,
`--stack-tag`, `--desktop-entry`); it prints how many.
`ctl bar [--follow]` prints a status-bar line (do not disturb, the mode, how many are held back, and
with `{missed}` in `--format` how many expired unclicked since the center was last opened, which
opening the center clears; `{snoozed}` counts snoozed ones, `{hidden}` names the hidden apps (else counts the hidden ones) and `{inhibit}` names what `ctl inhibit`
holds them back for; see `notifyd help ctl bar` for a polybar module). `history --app Slack --grep build --since 2h` narrows the history (`--app` and `--grep` take `/regex/` too); `stats [--since 12h]` counts it per app and rule, by how the notifications ended; `history --pick` picks one in fzf and shows it again. Each notification records its `sender` (the sending process's pid and name, its parent's name, and the `desktop-entry` hint): in `history --json`, `list --json` and `watch --json`, and as `via PROCESS (PARENT)` on `watch` lines. In the center: `j`/`k` or the arrows move between cards (and load more past the last), `g`/`G` first and last, `Enter` acts like a left click (shows a closed one again), `d`/`Delete` closes or forgets it, `z` snoozes an open one (`snooze-default`) or ends its snooze, `h` hides an open one or shows a hidden one, `H` does that for its app, `/` searches the cards as you type (summary, body or app, through the whole history; `Enter` or `Down` keeps the filter so `j`/`k` move through the matches, `Esc` clears it), `C` clears (during a search, only what matches), `u` puts back what was last cleared or forgotten (until notifyd restarts; `ctl forget --undo`), `r` types a reply (below), `e` shows the whole body of the selected card, `i` its details (app, icon, picture, sender, rules, times), `a` switches the history between grouped by app and one list, `p` toggles do not disturb, `m` the next mode, `space`/`n`/`N` play-pause, next and previous, `P` another player, `+`/`-` the volume, `?` or `Ctrl+/` shows a small window with all of these (any key closes it), `Esc`/`Ctrl+[`/`q` (or `center.toggle-key`) closes it. Center cards are built like the popups, each with its own style, preset, hidden parts and picture
sizes (history entries get today's rules again); the style key `center-selected` outlines the selected card. Those that timed out unclicked since you last opened it (what `{missed}` counts) have a colored edge until the next opening (`center-unread`). A left click on a closed card shows it again, a middle click forgets it, a right click shows its details. dunst's color hints (`fgcolor`, `bgcolor`, `frcolor`, `hlcolor`) color a single notification; `fgcolor` colors all its text, the preset's title, app name, time and urgency colors included (app name and time stay a little dimmer), unless a rule that matches sets `foreground`. `watch` streams the daemon's
event log, colored, or as JSON lines.
