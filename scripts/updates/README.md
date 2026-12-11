# Update scripts

For anything a new version has to do once on a computer that already has the
launcher: move a file, change a setting, install a package.

| Folder | Runs as | When |
|--------|---------|------|
| `scripts/updates/` | the user | every install and update, unattended |
| `system/updates/` | root | `install.sh --system`; the launcher asks the user to run it |

- Name: `001-short-name.sh`. They run in that order, each one once.
- `APPDIR` is the launcher folder. In `system/updates`, `TARGET_USER` and `TARGET_HOME` are the user.
- No questions: there is no terminal. In `scripts/updates`, no `sudo`.
- They also run on a new installation, and again if they failed: running one twice must do no harm.
- A script that fails cancels the update.
- Never rename or delete one that has been released.

What has run is listed in `~/.config/FreeTVLauncher/updates-done`.
