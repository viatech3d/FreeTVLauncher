# FreeTVLauncher

Android TV style home screen for a Linux living-room PC, used with a remote or a gamepad.

![Home screen](screenshots/home.jpg)

[![Buy Me a Coffee](https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png)](https://buymeacoffee.com/viatech3d)

If you enjoy this project, you can support it on
[Buy Me a Coffee](https://buymeacoffee.com/viatech3d). Thank you!

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Install](#install)
- [First steps](#first-steps)
- [Controls](#controls)
- [Home screen](#home-screen)
- [Store](#store)
- [YouTube](#youtube)
- [Rows from other apps](#rows-from-other-apps)
- [Cast from the phone](#cast-from-the-phone)
- [Settings](#settings)
- [Notifications](#notifications)
- [Parental control](#parental-control)
- [Desktop mode and kiosk lock](#desktop-mode-and-kiosk-lock)
- [Updates](#updates)
- [Boot animation](#boot-animation)
- [Troubleshooting](#troubleshooting)
- [Uninstall](#uninstall)
- [Command line](#command-line)
- [Privacy](#privacy)
- [Development](#development)

## Features

- Home screen with app rows, search and an app picker (`.desktop`, Flatpak, Snap)
- Store with apps from Flathub, installed without a password
- YouTube recommendations and subscriptions on the home screen
- Weather of a city next to the clock, with a forecast
- Cast from the phone: YouTube, and videos, photos and music over DLNA
- Several apps open at once, as on a TV
- Wallpaper and screensaver: color, photos, online photos or video
- Network, Bluetooth, sound, display and update settings, all from the remote
- Notifications, sleep timer, parental control, button remapping
- Kiosk lock: nobody leaves the launcher by accident
- Automatic updates
- English, Spanish, French, German and Italian

## Requirements

- Linux with Python 3.10 or higher
- `git`
- A remote, a gamepad or a keyboard

Developed on Kubuntu (Plasma, Wayland). Display settings need `kscreen-doctor` and system
updates need APT. PipeWire, BlueZ and NetworkManager are optional. The installer adds
`libmpv`, Flatpak and Flathub.

## Install

```bash
git clone https://github.com/viatech3d/FreeTVLauncher.git
cd FreeTVLauncher
./scripts/install.sh --system
```

Then restart the computer, or start it now:

```bash
systemctl --user restart freetvlauncher
```

Pick how much to install:

| Command | You get | Password |
|---|---|---|
| `./scripts/install.sh` | The app and its menu entry | No |
| `./scripts/install.sh --kiosk` | Also starts with the session | No |
| `./scripts/install.sh --system` | Everything: remote Home and Menu buttons, kiosk lock, gamepad vibration, system updates, boot animation, waking with a Bluetooth remote | Yes |

For a TV, use `--system`. Without it, start the launcher from the application menu or with
`./scripts/launcher.sh`.

The installed files point to this folder. If you move it, run the installer again.

## First steps

1. Open **Store**, pick the apps you want and install them. They are added to the home screen.
2. Apps already on the computer: **Settings > Apps**.
3. Set your wallpaper in **Settings > Wallpaper**.
4. Pair a Bluetooth remote or gamepad in **Settings > Remotes and accessories**.
5. If children use the TV, set a PIN in **Settings > System > Parental control**.

The language follows the system. To change it: **Settings > System > Language**.

## Controls

| Action | Remote / keyboard | Gamepad |
|---|---|---|
| Move | Arrows | D-pad, left stick |
| Open | OK / Enter | A |
| Options of an item | Hold OK, Menu, Options / `E` | Hold A, or X |
| Back | Back / Esc | B |
| Search | `F` | Y |
| Switch tab | Channel up, channel down / `Tab` | |
| Home screen, first app | TV | |
| Previous, next track | Rewind, fast forward | |
| Quick settings | Settings / `S` | Start |
| Volume | Volume keys, `+` `-` | LT / RT |

With `--system`, these work over any app:

| Button | Action |
|---|---|
| Home | Back to the launcher. The app stays open, paused |
| Home, held | Close the app |
| Menu | Play / pause |
| Menu, held | On-screen keyboard |
| Input | To the desktop, and back (with the PIN, if parental control is on) |
| OK | Reaches the app as Enter |
| Back | Reaches the app as Esc, which is what most apps go back with (also in games) |

Any other button can work as Home too: **Settings > Remotes and accessories > Home**. It
then stops doing what it did. When a button is already in use, the launcher asks first, and
the previous action loses it (the buttons needed to move around cannot be taken). A remote left without Menu still has it: in the launcher,
holding OK opens the options of an item, and **Hold OK as Menu in apps** (same page, off by
default) opens the keyboard or the game menu. The app also gets that OK press.

Some remotes send Home by themselves when Back is held, and only for an instant: with them,
close an app from its **Options** on the home screen.

The power button, of the computer or of the remote, suspends while the launcher runs.
Some Bluetooth remotes need a few seconds after waking the computer with Power. The launcher
counts them down and says when the remote is ready; pressing earlier makes it take longer.
Without an internet connection, opening an app asks first.

## Home screen

Apps are shown in rows. The ones open are in the first row: OK returns to them.

- **Options of an app** (hold OK): favorite, move, edit, close.
- **Move a row**: press Left on its first item, then OK. Up and Down move it, OK saves.
- **Rows**: choose them in Settings > Home screen.
- **Covers**: edit the app and pick a picture, or download one from
  [SteamGridDB](https://www.steamgriddb.com).
- **Weather**: next to the clock here and on the screensaver, and in the quick settings, with a
  page of the next hours and days. Without connection the last data stays for up to 3 hours,
  then it is hidden.

Search finds your apps:

![Search](screenshots/search.jpg)

## Store

Apps from Flathub, installed for your user. No password, no terminal.

- **Integrated**: the apps the launcher does more with, such as YouTube (VacuumTube), which brings
  YouTube to the home screen.
- **Popular, Video, Music, Games**: the most installed ones.
- **Installed** and **Search**.

OK on an app to install, open or remove it.

## YouTube

1. Install **YouTube** (the VacuumTube app) from the store.
2. Open it and sign in.

The home screen then shows your recommendations and subscriptions. Turn the rows off in
Settings > YouTube.

## Rows from other apps

An app can add its own rows to the home screen. It writes a JSON file to
`~/.config/FreeTVLauncher/sources/`; each row shows as cards, like YouTube.

```json
{"schema": "ftvl.rows/1", "id": "app", "name": "App", "updated": 0,
 "app": {"play": ["/usr/bin/app", "--play", "{target}"],
         "open": ["/usr/bin/app", "--open", "{target}"],
         "refresh": ["/usr/bin/app", "--export"]},
 "rows": [{"id": "continue", "title": "Continue", "items": [
   {"id": "a1", "title": "Title", "subtitle": "S1 · E2", "meta": "2024 · Drama",
    "overview": "Short text.", "card": "https://example.com/card.jpg",
    "backdrop": "https://example.com/back.jpg", "progress": 0.4,
    "badge": "New", "action": "play", "target": "a1"}]}]}
```

`card` is a 16:9 image (URL or local path). `action` picks `play` or `open`, and `{target}`
is replaced in that command. Commands start with an absolute path and run without a shell.
`refresh` is optional: the launcher runs it every few hours to update the file. The rows
show while the app is installed.

## Cast from the phone

Send videos to the TV, with the phone as the remote. It is off until you turn it on in
**Settings > Cast from the phone**. The phone and the TV have to be on the same network.

| What | How |
|---|---|
| YouTube | Needs the **YouTube** app of the store. In the YouTube app of the phone, tap the cast icon and choose the TV |
| Videos, photos and music | With an app that sends by DLNA, such as BubbleUPnP or Web Video Caster |

- Home closes what came from the phone. An app that was open stays paused behind.
- For videos, photos and music: OK pauses, Left and Right jump 10 seconds, Back closes.
- While YouTube is open, the phone may list the TV twice. The second one is YouTube's own app:
  it can be turned off there, in Device discoverability.
- If the computer has a firewall on, the same page has a button to let phones through. To undo
  it: `sudo system/cast-firewall.sh remove`.

It is not a Chromecast: Netflix, Disney+, Chrome tabs and the screen of the phone only go to
devices certified by Google.

## Settings

The gear on the home screen opens the settings. `S` or Start opens the quick ones.

| Quick settings | Settings |
|---|---|
| ![Quick settings](screenshots/quick-settings.jpg) | ![Settings](screenshots/settings.jpg) |

| Section | What is there |
|---|---|
| Network & Internet | Wi-Fi and cable |
| YouTube | Home screen rows |
| Cast from the phone | What phones can send, name of the TV |
| Apps | Add, edit and remove apps, categories, covers |
| Home screen | Rows, clock, weather, sounds |
| Wallpaper | Color, photo, slideshow, online photos, video |
| Screensaver | When it starts and what it shows |
| Display and sound | Resolution, refresh rate, audio output |
| Remotes and accessories | Bluetooth, button remapping, on-screen keyboard |
| System | Updates, language, parental control, kiosk lock, power, backup |

![System settings](screenshots/system.jpg)

**Weather**: choose a city in **Settings > Home screen > Weather**, where you can also change or
remove it and pick ºC or ºF. It is off until you choose one; your location is not detected.

When nobody is using the TV, the screensaver starts and later the computer sleeps, never
during playback (30 minutes by default, needs `--system`). It wakes up in the launcher: the
desktop's lock screen is off while the launcher runs, and as you had it when it closes.

**On-screen keyboard**: hold Menu over an app. It works on X11 apps. For Wayland apps it
needs Plasma, turned on in Remotes and accessories; Chromium based ones also need
`--enable-wayland-ime`.

## Notifications

The bell keeps what needs attention: updates available or installed, restart pending,
failed updates and missing system services.

![Notifications](screenshots/notifications.jpg)

OK opens it, Right dismisses it. Everything else is only shown for a moment.

## Parental control

Settings > System > Parental control. Choose a PIN and a security question, used if you
forget it.

The PIN is asked at power-on, to install or remove apps, to enter desktop mode, to turn
off the kiosk lock, to restore a backup and to reset the settings.

After 5 wrong PINs in a row there is a wait of 30 seconds, then 1 minute, 5 minutes and, from
the 8th on, 15 minutes. The right PIN starts the count again. The security question has its own
count, with the same waits. Restarting the computer does not skip a wait: it begins again.

If you remember neither the PIN nor the answer, or the TV says that the saved PIN is damaged,
remove it from another computer over SSH, with the user of the TV:

```bash
systemctl --user stop freetvlauncher
rm -f ~/.config/FreeTVLauncher/parental_control.json ~/.config/FreeTVLauncher/parental_control.bak.json ~/.config/FreeTVLauncher/parental_attempts.json
systemctl --user start freetvlauncher
```

Remove the three files: with only the first one gone, the PIN comes back from its copy. Then
choose a new PIN in Settings. Apps and settings are kept.

SSH has to be on beforehand (`sudo apt install openssh-server`). Without it, start the computer
once in a text console, with a keyboard:

1. Restart it: **Restart** on the damaged data screen, or the power button on the PIN screen.
2. Open the GRUB menu while it starts: Esc with UEFI, Shift with BIOS.
3. On the first entry press `e`. At the end of the line that starts with `linux`, add a space
   and `systemd.unit=multi-user.target` (GRUB uses the US keyboard layout). It only lasts for
   that start.
4. Press Ctrl+X or F10 and log in with the user of the TV.
5. Run the same `rm -f`, without the `systemctl` commands, and then `sudo reboot`.

Installed without `--kiosk` or `--system`, close the launcher and open it again instead of the
two `systemctl` commands.

## Desktop mode and kiosk lock

With `--system` or `--kiosk`, the shortcuts that would leave the launcher do nothing: the
Windows key, Alt+Tab, Alt+F4, Alt+F2, Alt+Space, Alt+Esc, Ctrl+Esc, Ctrl+F1-F12,
Ctrl+Alt+anything, Print Screen and the keys that open programs. The window cannot be
closed, and on KDE the screen corners are off. Touchpad gestures are not blocked.
The keyboard part needs `--system`.

To use the computer as usual, enter **desktop mode**:

| How | |
|---|---|
| Settings > Enter desktop mode | Closes the open apps, then shows the desktop |
| Hold Ctrl+Alt+Esc for 5 seconds | Emergency exit |
| `freetvlauncher-ctl desktop` | Over SSH |

Return with the Home button, from the taskbar or from the application menu.

To turn the lock off for good: Settings > System > Lock keyboard shortcuts.

## Updates

FreeTVLauncher looks for a new version and installs it when the TV is not in use. Turn it
off in Settings > System > Updates, where apps and system packages are updated too.

A git clone is only updated on `main` without local changes or commits. If a version changes the
system services, a notification asks to install them.

## Boot animation

`install.sh --system` puts an animation while the computer starts and switches off, in the
place of the distribution's, and the same picture while KDE Plasma starts. Plasma's wallpaper
becomes black, as it is seen for a moment before the launcher. It needs Plymouth, with
`quiet splash` in the kernel options; without Plymouth it is skipped.

| Command | What it does |
|---|---|
| `./scripts/boot-splash.sh remove` | Back to what there was before. Updates do not bring it back |
| `./scripts/boot-splash.sh install` | Puts it again |

The images are drawn by `scripts/make-boot-splash.py`.

## Troubleshooting

| Problem | What to do |
|---|---|
| The keyboard does nothing | `systemctl --user stop freetvlauncher` over SSH, or restart the computer |
| Home and Menu buttons do nothing | `./scripts/install.sh --system` |
| Shortcuts are not blocked | `./scripts/install.sh --system`, and check Settings > System > Lock keyboard shortcuts |
| The phone does not find the TV | Same network? Guest Wi-Fi and "client isolation" of the router keep them apart. On the TV: Settings > Cast from the phone |
| The TV is found but nothing opens | Let it through the firewall, in the same page |
| The store is empty | Check the network, and that `flatpak` is installed |

Log: `journalctl --user -u freetvlauncher`

## Uninstall

```bash
systemctl --user disable --now freetvlauncher
rm ~/.config/systemd/user/freetvlauncher.service
rm ~/.local/share/applications/freetvlauncher.desktop
rm ~/.local/bin/freetvlauncher-*
```

If installed with `--system`:

```bash
sudo systemctl disable --now freetvlauncher-remote-home
sudo rm /etc/systemd/system/freetvlauncher-*.service
sudo rm /etc/polkit-1/rules.d/50-freetvlauncher-system-update.rules
sudo rm /etc/udev/rules.d/60-freetvlauncher-uinput.rules
sudo rm /etc/udev/rules.d/61-freetvlauncher-gamepad.rules
sudo rm /etc/modules-load.d/freetvlauncher.conf
```

Then delete the launcher folder and, for the settings,
`~/.config/FreeTVLauncher/`.

## Command line

```bash
freetvlauncher-ctl state|info|show|close|home|quick|desktop|resume
freetvlauncher-ctl launch <app name>
freetvlauncher-ctl video <youtube id>
```

## Privacy

Settings stay in `~/.config/FreeTVLauncher/`.

- The YouTube rows read the session VacuumTube stores locally and send it only to Google.
- Cover search sends the name of the app to SteamGridDB.
  They use an unofficial API and can be turned off.
- With Cast from the phone on, any device of your home network can send to the TV. It opens
  TCP port 48010 and answers on UDP 1900, only to private addresses. Off by default.
- Only if you use the weather, Open-Meteo gets the text you search, the language, the
  coordinates of the city rounded to 2 decimals, the name "FreeTVLauncher" and your IP address.
  According to [its terms](https://open-meteo.com/en/terms), it keeps logs with the IP address
  and the coordinates for 90 days.
- `--system` installs a service that reads the remote and the keyboard. It stores and
  sends nothing.
- It also installs a polkit rule that lets your user start the system upgrade without a
  password, a udev rule that gives the logged in user a virtual keyboard
  (`/dev/uinput`), and one that turns on vibration for a PlayStation USB adapter
  (`0810:0003`).

## Development

| Path | Content |
|---|---|
| `scripts/` | Installer, start and release scripts |
| `system/` | Helper commands, services and permissions |
| `modules/`, `locales/`, `assets/` | Application |
| `tests/` | Tests |

```bash
venv/bin/python -m unittest discover tests
```

- Notifications, desktop mode and kiosk lock: [modules/KIOSK.md](modules/KIOSK.md)
- Scripts that run once on update: [scripts/updates/README.md](scripts/updates/README.md)
- Translating: copy `locales/es.json` to `locales/<code>.json` and translate the values.
- Own app banners (16:9) go in `assets/art/`.

Releases are published by hand: Actions > Release > Run workflow, with a version `X.Y.Z`
and an optional short text (200 characters) shown in the update notice.

## Support the project

If FreeTVLauncher is useful to you, you can buy me a coffee:

[![Buy Me a Coffee](https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png)](https://buymeacoffee.com/viatech3d)

## License

MIT, see [LICENSE](LICENSE). Roboto and Material Icons are under Apache 2.0.

Weather data by [Open-Meteo](https://open-meteo.com/), under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); the launcher rounds and converts the
temperatures. Place names by [GeoNames](https://www.geonames.org/). The free Open-Meteo service is
for non-commercial use only.

FreeTVLauncher is not affiliated with Google. Names and trademarks belong to their owners.
