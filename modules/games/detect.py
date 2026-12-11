"""Finding an emulator on this computer: the user's choice, flatpak, the system or an AppImage."""
import os
import shutil
import subprocess
from pathlib import Path

APPIMAGE_DIRS = ('Applications', 'AppImages', 'Apps', 'Downloads', 'Desktop', '.local/bin', 'bin', 'opt')


class Found:
    """argv: what starts it. flatpak: its id when it is one."""

    def __init__(self, kind, argv, flatpak=None, command=None):
        self.kind, self.argv, self.flatpak, self.command = kind, list(argv), flatpak, command

    @property
    def sandboxed(self):
        return self.kind == 'flatpak'

    def label(self):
        return {'flatpak': 'Flatpak', 'system': '', 'appimage': 'AppImage', 'custom': ''}[self.kind]


def _flatpak_installed(app_id):
    if not shutil.which('flatpak'):
        return False
    for base in (Path.home() / '.local/share/flatpak', Path('/var/lib/flatpak')):
        if (base / 'app' / app_id / 'current').exists():
            return True
    try:
        return subprocess.run(['flatpak', 'info', app_id], capture_output=True, timeout=8).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _appimage(prefix):
    prefix = prefix.lower()
    for d in APPIMAGE_DIRS:
        folder = Path.home() / d
        try:
            names = sorted(os.listdir(folder), reverse=True)
        except OSError:
            continue
        for n in names:
            f = folder / n
            if n.lower().startswith(prefix) and n.lower().endswith('.appimage') and os.access(f, os.X_OK):
                return f
    return None


def find(emu, custom=''):
    """The Found of `emu`, or None. `custom` is a program the user chose."""
    custom = (custom or '').strip()
    if custom and os.access(os.path.expanduser(custom), os.X_OK):
        return Found('custom', [os.path.expanduser(custom)])
    if _flatpak_installed(emu.flatpak):
        argv = ['flatpak', 'run']
        if emu.flatpak_command:
            argv.append(f'--command={emu.flatpak_command}')
        return Found('flatpak', argv, flatpak=emu.flatpak)
    for name in emu.binaries:
        path = shutil.which(name)
        if path:
            return Found('system', [path])
    image = _appimage(emu.appimage) if emu.appimage else None
    if image:
        return Found('appimage', [str(image)])
    return None


def installed(store, emulators):
    """The emulators this computer has: only they take part."""
    return [e for e in emulators if find(e, store.emulator(e.id).get('command'))]
