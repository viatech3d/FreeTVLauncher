# Notifications, desktop mode and kiosk lock

## Notifications

| Call | Shows |
|---|---|
| `L.toast(text, icon)` | A toast |
| `L.notify(key, title, text, icon, action, arg, tag)` | A toast, and kept behind the bell |
| `L.forget_notice(key)` | Removes it: it no longer applies |

- `key`: a new one replaces the old one with the same key.
- `tag`: what it is about. For notices raised again and again: the same tag is not shown
  twice, nor again once dismissed.
- `action`: what OK does, by name, so it works after a restart. Handled in
  `FreeTVLauncher.run_notice`: `updates`, `install_system`, `restart_computer`, `bios`
  (`arg`: emulator id), `game` (`arg`: game path).

| Key | When | Action |
|---|---|---|
| `updates` | Updates available | `updates` |
| `updated` | A new version was installed | |
| `update-apps`, `update-system`, `update-launcher` | An update failed | `updates` |
| `reboot` | Restart needed | `restart_computer` |
| `system` | System services need installing | `install_system` |
| `keylock` | The keyboard cannot be locked | `install_system` |
| `bios-<emulator>` | A BIOS is missing, or its download failed | `bios` |
| `cast` | A phone sent a YouTube video and the app is missing | |
| `game:<path>` | A game did not start | `game` |

Stored in `~/.config/FreeTVLauncher/notifications.json`, 30 at most.
Code: `modules/notices.py` (store), `modules/atv/notifications.py` (panel).

## Desktop mode

`request_desktop` asks (PIN, confirmation) and `open_desktop` does it: closes apps, games
and the on-screen keyboard, releases the lock and minimizes every window (KWin script, or
`wmctrl` on X11). A running update is left alone.

It ends when the launcher gets the focus or receives `show`. Starting the launcher while
it runs sends `show` and exits. The flag `$XDG_RUNTIME_DIR/freetvlauncher-desktop` keeps
the mode across a restart of the launcher.

## Kiosk lock

On by default when the kiosk service is installed (`lock_keys` in `launcher_apps.json`).
Locked means the option is on and desktop mode is off.

While locked, every 2 seconds the launcher (`modules/kiosk.py`):

- touches `$XDG_RUNTIME_DIR/freetvlauncher-keylock`
- takes the focus back if it lost it with no app open, unless a password is being asked
  for (`password_prompt()`: polkit, `pkexec`, askpass, pinentry). The same when an app
  closes
- keeps the KWin screen corners off. The previous values are saved in
  `screen_corners.json` and restored on unlock.
- keeps every popup of Plasma off (`modules/system_osd.py`), and the volume and mute
  indicators hidden even if ours cannot be shown above other apps

While a password is asked for, the launcher ignores keyboard, mouse, gamepad and remote
commands, but `freetvlauncher-ctl desktop` and, without parental control, Ctrl+Alt+Esc.

The keyboard is not locked while a key is held, so an Alt+Tab repeated without letting go
of Alt still works right after desktop mode. For 15 seconds the launcher takes the focus
back at once (`_guard_focus`), on KDE with a KWin script.

It also ignores close requests from the window manager.

The panels of the desktop (taskbar) are only seen in desktop mode. On KDE, a KWin script
(`modules/app_panels.js`) keeps them transparent and below the windows: KWin would put them
over a game that loses the focus to the pause menu. It is loaded by the service before the
launcher starts, undone in desktop mode and, whatever way the launcher ends, by
`ExecStopPost`. With the lock off, they are hidden only while an app is in front.

On KDE, a KWin script (`modules/app_prompts.js`) gives the focus back to a password dialog
while it is open, if the launcher or a full screen app takes it. The full screen window
behind is kept above the panels, so they cannot be clicked.

The input service (`system/bin/freetvlauncher-keylock.py`) locks while that file is less
than 8 seconds old:

1. Creates a virtual copy of each keyboard, mouse included, named
   `FreeTVLauncher filtered ...`.
2. Grabs the real one once no key is held.
3. Repeats every event on the copy, except the blocked shortcuts.

Not touched: gamepads, power buttons, touchscreens and tablets, and the launcher's own
virtual keyboard. Right Alt still types (AltGr). The grab ends if the service dies.

The service reports `ok` or `no-uinput` in `freetvlauncher-keylock-status`. If the lock
is on and no `ok` arrives, the `keylock` notification is raised.

The blocked keys are in `blocked()`. Tests: `tests/test_keylock.py`.

### Problems

| Symptom | Do |
|---|---|
| Keyboard does nothing | `systemctl --user stop freetvlauncher` |
| Shortcuts not blocked | `grep filtered /proc/bus/input/devices` should list the keyboards. If not: `./scripts/install.sh --system` |
| Mouse or key repeat feels different | KDE settings are per device: set them for the `FreeTVLauncher filtered` one |
