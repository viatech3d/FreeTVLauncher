# Retroteca

The games screen: every game of every installed emulator, started without the
emulator's own window. This file lists what it does and how to add a system.
Every system must have everything listed here.

## Systems

| Id | Emulator | Console | Controllers | Roms folder | BIOS |
|----|----------|---------|-------------|-------------|------|
| `dolphin` | Dolphin | GameCube, Wii | 4 | `roms/gamecube`, `roms/wii` | no |
| `pcsx2` | PCSX2 | PlayStation 2 | 2 | `roms/ps2` | yes |
| `duckstation` | DuckStation | PlayStation | 2 | `roms/ps1` | yes |
| `flycast` | Flycast | Dreamcast | 4 | `roms/dreamcast` | no |
| `rmg` | RMG | Nintendo 64 | 4 | `roms/n64` | no |

Controllers is the number of ports of the original console, without multitaps.
On Wii only GameCube controllers are set up, not Wii Remotes.

## Features

| Feature | What the user gets | Where |
|---------|--------------------|-------|
| Detection | Only installed emulators show: flatpak, system package, AppImage or a chosen program | `detect.py` |
| Library | Games in `roms/<system>/` and added folders, subfolders included. Extra discs are hidden | `library.py`, `identify.py` |
| One game per disc | A disc in several files is one entry: tracks, `.cue`, `.gdi`, `.ccd`, `.mds`. A missing or wrong `.cue` is made in the user's config, never beside the game | `discs.py` |
| Lists | All, Recent, Favorites and one per console. LT and RT jump by letter | `modules/atv/games.py` |
| Covers | Image beside the game, else downloaded. Search by name, or pick a file | `covers.py`, `modules/atv/cover_picker.py` |
| Start | Full screen, no emulator windows, menus or questions | `launch.py`, `emulators.py` |
| Continue | A game with save states asks: continue from the latest, or start over | `states.py`, `modules/atv/resume_prompt.py` |
| Slot pictures | Screenshot and date of each slot in the pause menu, and of the state to continue from | `states.py`, `modules/atv/games_look.py` |
| One at a time | Starting a game with another one open asks: return to it, or close it | `FreeTVLauncher.py`, `modules/atv/resume_prompt.py` |
| Broken games | Back to the games screen with a notice | `check.py`, `health.py` |
| Controllers | One per port, set up at each start. Vibration, swap A and B | `controllers.py`, `emulators.py` |
| Ports | Which pad is in each port, in the controller settings | `games_settings.py` |
| Times and hours played | Under the grid and in the page of the game | `playtime.py`, `store.py` |
| Pause menu | Resume, save, load, slot 1-8, quit. Button chosen by the user | `modules/atv/games.py`, `modules/keysend.py` |
| Settings | Per emulator, and per game | `emulators.py`, `modules/atv/games_settings.py` |
| BIOS | Imported from a file, zip or folder, or downloaded from a URL the user types. Never on its own | `bios.py`, `biosfetch.py` |
| Photos | The console beside its list, with covers shaped like its boxes | `assets/games/`, `modules/atv/games_look.py` |
| Styles | Looks of the games screen, button layout | `modules/atv/games_look.py`, `modules/atv/glyphs.py` |
| Folders | Games, BIOS and saves inside the launcher. A changed emulator file is backed up first | `paths.py`, `inifile.py` |

## Rules

- No emulator window, dialog or menu is ever seen. The pause menu is ours.
- Nothing to configure before the first game.
- BIOS files and games are never part of the repository.
- No paths or names of one computer.
- Visible text goes through `tr()` and into every file in `locales/`.

## Common to all systems

These need nothing from a new emulator: lists, favorites, recent games, cover
search, the pause menu, per game settings, times and hours played.

Times and hours played, kept in `games_stats.json` in the user's config:

- A play is counted when the emulator starts. Going back to an open game is not a new one.
- Time counts only with the game on screen: not in the pause menu, the home screen or the desktop.
- A start that fails counts neither.
- It is saved every minute and when the game or the launcher closes.

## Adding a system

### 1. Backend

Add a subclass of `Emulator` in `emulators.py` and put it in `EMULATORS`.

Attributes:

| Attribute | Meaning |
|-----------|---------|
| `id`, `name`, `platform` | Key, emulator name, console name shown |
| `players` | Controller ports of the console that the emulator handles |
| `cover_size` | Width and height of a cover in its list |
| `extensions` | Game files it opens |
| `sure_extensions` | Of those, the ones other consoles have too: listed only if the disc says its console |
| `systems` | Folder names under `roms/` |
| `accepts`, `folder_hints` | Disc kinds from `identify.sniff`, words in folder names |
| `flatpak`, `flatpak_command`, `binaries`, `appimage` | How to find and run it |
| `config_name`, `ini` | Its config folder and main settings file |
| `settings` | `Setting` list shown to the user: video, resolution, language and so on |
| `needs_bios` | Also set `is_bios` and `ini_values` |
| `boot_error`, `boot_steps` | How its output tells a game did not start (see 4) |
| `needs_code`, `boot_code` | Its states are named after the code of the game, and how its output tells that code |
| `own_menu` | It opens a menu with Select or Guide: those buttons are hidden from it |
| `needs_mappings` | It needs the launcher's names or layout of the pads |
| `reserved_keys`, `hotkey_section`, `key_value`, `unbound` | Keys of its own that would clash with save and load |
| `first_values` | Written only to a new settings file, to avoid its first-run questions |
| `shot_key` | Key code of its screenshot, only if its states carry no picture |
| `vibration_toggle` | False when vibration is not a switch of its own |

Methods:

| Method | Returns |
|--------|---------|
| `args(path, values)` | Command line: full screen, no window, quit with the game |
| `storage(home)` | Settings and arguments that keep saves in `saves/<id>/` |
| `ini_values`, `setting_files`, `extra_files` | Settings written before each start |
| `hotkeys()`, `state_script(kind, slot, current)` | Save and load keys for 8 slots |
| `slot_args(slot)` | Command line to start on a slot |
| `state_file(home, game, slot)` | The file of a save state, or None |
| `state_whole(file)` | Whether a state just written has its end, if the file can tell |
| `resume_args(state)` | Command line to boot on a state `(slot, file)`; with None, to boot fresh |
| `state_picture(file)` | The picture inside a state: PNG bytes or `(width, height, RGBA)` |
| `shots_dir(home)` | Where its screenshots are written, with `shot_key` |
| `command(args, extra)` | Where the extra arguments go, if not at the end |
| `controller_files(pads, opts)`, `controller_args(pads, opts)` | Setup of every port |

### 2. Controllers

`pads` is the list of connected controller names, in SDL order. For each port
from 1 to `players`:

- with a pad: plug a standard controller and bind it to that pad;
- without: leave the port empty, so the game does not see a missing player.

Add the button bindings to `controllers.py`.

Check how the emulator tells pads apart. By number (PCSX2, DuckStation, RMG),
by number among pads of the same name (Dolphin), or by a port setting
(Flycast). Two equal pads and two different ones must both work.

### 3. Save states

One key does one thing: no combinations, since some emulators also see the key
alone. Clear the emulator's own hotkeys on those keys. Saving and loading must
not show the emulator's slot picker.

Every slot needs a picture. If the state file has one, read it in
`state_picture`. If not, set `shot_key`, bind the emulator's screenshot to that
key and turn off its on-screen messages. The launcher presses it after saving
and keeps the file in `saves/<id>/thumbs/`.

`states.save` waits for the file of the state, whole, and presses again if it does not
come: PlayStation emulators refuse while the game writes its memory card. Meanwhile the
pause menu waits and the game is neither frozen nor closed. If it fails, the menu says so.

The code of a game comes from its emulator's output and is kept in `games_stats.json`;
`identify.sniff` reads it from the disc, but not from every kind of file (`.chd`, `.ecm`).

### 4. Broken games

- `check.py`: add the first bytes of each new file type.
- Run the emulator on a broken file and read its output. If it exits by itself,
  nothing else is needed. If it prints an error and stays, set `boot_error`.
  If it says nothing, set `boot_steps`.

### 5. Other tables

- `covers.py`: `SYSTEMS` (libretro-thumbnails name), `ALSO_SEARCH`.
- `identify.py`: read the code and title from the disc, if it has them.
- `assets/games/<uuid>.dat`: photo of the console, transparent, public domain. Make it from a webp with `python -m modules.games.sealed photo.webp assets/games/<uuid>.dat` and set `photo` in the emulator.
- `README.md` at the root: console, emulator and roms folder.
- The table at the top of this file.

### 6. Tests

`ContractTest` in `tests/test_games_players.py` checks every backend. Add the
controller count to `test_controllers_of_each_console` and tests for the new
files and keys.

```
python -m unittest discover -s tests -t .
```

### 7. On the real thing

Tests do not run emulators. With real games, check:

1. First start with no earlier config: no questions, no windows.
2. The game starts full screen with its cover on the loading screen.
3. Every port works in a multiplayer game, with `players` pads connected.
4. Pause menu opens; save and load work on slots 1 and 8, with nothing of the emulator showing.
5. Each saved slot shows the picture of that moment; an unused one says it is empty.
6. Opening the game again offers to continue, and it boots on the latest state.
7. Quit returns to the games screen, without seeing the home screen.
8. A broken file returns to the games screen with a notice.
9. Saves appear in `saves/<id>/`.
10. Time played grows while playing and not while paused.
11. Every setting changes something.
