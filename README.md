# notifyd

A desktop notification daemon (freedesktop `org.freedesktop.Notifications`) for X11 that
combines the best parts of deadd-notification-center and dunst:

- deadd's look as the default: a black translucent card, no frame, shadow from the compositor
- a short YAML config, with importers for an existing deadd or dunst config
- rules that restyle, retime, re-icon, rewrite or hide notifications as they arrive, move them to a
  stack of their own (a volume bar at the bottom center, chat at the top right), drop actions, run
  commands when they arrive, are acted on or close, or pass them through a `filter` script first
- hiding: an app, or one notification with all its updates, for good or for a while (`notifyd ctl hide --app Slack
  --for 1h`, `H` in the center, or a click)
- a size, a place on the screen and hidden parts for one notification, from a rule or its sender
- a notification center with the history, now playing, volume, sliders of your own, do not disturb and modes,
  run from the keyboard, where a chat notification can be answered (inline reply), also after its popup
  timed out (`on-expire: hide`)
- popups on one monitor, or on every one (`position.monitor: all`)
- do not disturb for a while (`notifyd ctl pause --for 1h`), timed modes, closing by app or text,
  and a status-bar line with what is held back or was missed
- a Copy button for one-time codes, and popups that screen readers announce
- 17 preset styles (deadd, dunst, swaync, Catppuccin, Dracula, Gruvbox, Nord, Rosé Pine, Kanagawa,
  Solarized, ...) you can switch between and preview live, or all side by side with `just preview`
- full Pango markup, plus named styles (`<span class="accent">`) that follow the preset
- `notifyd-send` (also `notifyd send`), notify-send and notify-send.py in one, with flags for notifyd's hints;
  it works with any notification daemon
- a colorful, structured log of every notification and what the rules did to it

## Install

Needs Python 3.11+, PyGObject with GTK 3, and PyYAML (all from the distribution packages:
`python3-gi`, `gir1.2-gtk-3.0`, `python3-yaml`). A compositor (picom) gives translucency and shadows.
`just install` runs it from the checkout; as a package, install it next to the system's PyGObject
(`pipx install --system-site-packages .`, or in a venv made with `--system-site-packages`;
add `pip install --no-build-isolation` offline), else pip tries to build PyGObject from source.

```sh
just install                 # links bin/notifyd, bin/notifyd-send, the man pages and the systemd user unit,
                             # writes completions
just import-deadd            # writes ~/.config/notifyd/config.yaml from ~/.config/deadd
notifyd daemon --replace     # try it in the foreground, taking over from the running daemon
                             # (Ctrl-C hands nothing back: restart the old one yourself)
```

To keep it, run it as the `notifyd.service` user unit instead of the old daemon's. With
`notify-daemon` from [~/.shell](https://github.com/njhoffman/shell) that is
`notify-daemon use notifyd`: it stops and disables the other daemons' units, enables and starts
notifyd's, and points D-Bus activation at it (`notify-daemon use deadd` goes back). Without it:
disable the old daemon's unit, then `systemctl --user enable --now notifyd.service`. The unit
starts with `xsession.target`, which the X session (the i3 config here) has to start. Its log is
`notifyd ctl watch` (live, colored) or `journalctl --user -u notifyd`.

## Use

```sh
notifyd-send -a backdrop --image ~/pic.jpg 'New wallpaper' '<span class="muted">ocean, waves</span>'
notifyd-send --tag volume --progress 60 -a Volume 'Volume 60%'
notifyd-send -A 'change=Change layout' 'Monitors changed'     # prints "change" when clicked
notifyd-send 'Monitors changed' --action change:Change keep:Keep   # notify-send.py's form works too
notifyd-send --title-end '★ 4.5' --fg '#ffd7d7' --bg '#5a1d1d' 'Song' 'Artist'
notifyd ctl watch            # the live, colored event log
notifyd-send --position top-center --width 600 --hide-parts app-icon,time 'A wide one' 'up in the middle'
notifyd ctl hide --app Slack --for 1h        # its notifications stay off the screen for an hour
notifyd ctl history --app Slack --since 2h   # the closed ones; also --grep TEXT
notifyd ctl stats            # how many per app and rule, and how they ended: what needs a rule
notifyd check                # what is wrong with the config, its styles included
notifyd presets --pick       # browse presets with a live preview
notifyd icons --pick         # browse the icon theme's icons (preview, popup); `notifyd icons volume` lists
just preview                 # every preset side by side (--each: one at a time; --urgency critical)
notifyd rules --app MPD --summary 'Song'   # which rules match, and the result
notifyd ctl rule slack-quiet off             # turn a rule off in the running daemon (kept across restarts)
```

`notifyd help [COMMAND]` (or `COMMAND --help`) and `man notifyd` cover every command; `notifyd completion zsh|bash|fish`
and `notifyd-send --completion zsh|bash|fish` print completion scripts (`just completions` installs
them); ids, app names, rules and modes complete from the running daemon. `just demo` tours the
fields, markup, styles, rules, snooze, do not disturb, flood control, the history and presets on a private daemon (its own bus and history, shown on your
display); `just demo --step` waits for Enter between sections, `--section NAME` runs one. `docs/config.md` describes the config, rules, styles and markup;
`docs/presets.md` shows the presets; `examples/config.yaml` is this desktop's deadd setup with longer song and wallpaper notifications.

### Commands

<!-- notifyd --help: written by `just docs` -->
```
notifyd - Desktop notification daemon for X11: rules, presets, a colorful log

Usage:
  notifyd COMMAND [ARGUMENTS] [switches]
  notifyd --version

Commands:
  daemon      Run the notification daemon in the foreground
  send        Send a notification, with notify-send's and notify-send.py's flags
  ctl         Control the running daemon
  presets     List the presets, or pick one with a live preview
  icons       List the icon theme's icons, or pick one with a preview
  import      Convert deadd's or dunst's config to a notifyd config
  check       Validate the config file
  rules       Show which rules match a notification, and what it would get
  completion  Print the zsh, bash or fish completion script
  manpage     Print the man page of notifyd or notifyd-send
  help        Show the help of a command, or the page of a value
  version     Print the version

Durations:
  DURATION  90s, 30m, 1h, 1d, 2w, also 1500ms; snooze and --for take up to 30 days, --since up to 10
            years

Switches:
  -h, --help     Show this help
  -V, --version  Print the version

Examples:
  notifyd daemon --replace
      Take over from the running notification daemon
  notifyd send 'Hello' '<b>world</b>'
      Send a notification
  notifyd ctl pause --for 1h
      Do not disturb for an hour
  notifyd presets --pick
      Pick a preset with a live preview
  notifyd rules --app musicman
      Which rules a notification from musicman meets

Run notifyd COMMAND --help for details.
```
<!-- end of notifyd --help -->

## Development

`just test` (pytest, in parallel after `just test-setup`; the daemon tests start their own D-Bus and Xvfb), `just lint` (ruff),
`just run` (the daemon from the checkout). `docs/research.md` surveys other daemons,
`docs/design.md` has the architecture, `TODO.md` the open work.

## License

MIT, see `LICENSE`.
