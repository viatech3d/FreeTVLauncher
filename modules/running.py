"""
The apps opened from the launcher that are still running. Each one starts in its
own session, whose id (the pid of the command) is how it is followed and closed.
"""
import os
import re
import shlex
import shutil
import signal
import subprocess

import psutil

# not the app itself
_WRAPPERS = {'bash', 'sh', 'env', 'flatpak', 'snap', 'python', 'python3'}
# they hold the app (its shell, its sandbox): told to end, they take it down at
# once, before it has saved anything
_HOLDERS = {'sh', 'bash', 'dash', 'env', 'flatpak', 'bwrap', 'xdg-dbus-proxy'}


def flatpak_id(command):
    if 'flatpak' not in command:
        return None
    return next((t for t in command.split() if re.fullmatch(r'[A-Za-z_][\w-]*(\.[\w-]+){2,}', t)), None)


def window_names(app):
    """What the window class or desktop file of the app may be called (lower case)."""
    command = app.get('path', '')
    try:
        parts = shlex.split(command)
    except ValueError:
        parts = command.split()
    names = [app.get('desktop_id', ''), flatpak_id(command) or '']
    names += [p.split('=', 1)[1] for p in parts if p.startswith('--command=')]
    names += parts[:1]
    names = (os.path.basename(n).removesuffix('.desktop').lower() for n in names)
    return sorted({n for n in names if n and n not in _WRAPPERS})


def alive(pid):
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:
        return True


def process_ids(pid, app):
    """Every process of the app: its session and, for flatpak, its scope."""
    marker = f'app-flatpak-{flatpak_id(app.get("path", ""))}-'
    found = []
    for other in psutil.pids():
        try:
            if os.getsid(other) == pid:
                found.append(other)
                continue
            with open(f'/proc/{other}/cgroup') as f:
                if marker in f.read():
                    found.append(other)
        except OSError:
            pass
    return [p for p in found if alive(p)]


def freeze(pid, app):
    """Stop the app where it is, sound included. Returns what to thaw."""
    stopped = [p for p in process_ids(pid, app) if p != os.getpid()]
    _signal(stopped, signal.SIGSTOP)
    return stopped


def thaw(pids):
    _signal(pids, signal.SIGCONT)


def _signal(pids, sig):
    for pid in pids:
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def kill(pid, app):
    """Close the app at once, without letting it draw its last frames."""
    _signal(process_ids(pid, app), signal.SIGKILL)
    app_id = flatpak_id(app.get('path', ''))
    if app_id and shutil.which('flatpak'):
        subprocess.Popen(['flatpak', 'kill', app_id], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _name(process):
    try:
        return process.name()
    except psutil.Error:
        return ''


def _helper(process):
    """A part of a Chromium app (its network, its windows), ended by the app."""
    try:
        return any('--type=' in arg for arg in process.cmdline())
    except psutil.Error:
        return False


def _to_ask(pids):
    """Of the processes of an app, the ones to ask to close: the first below
    whatever holds it, never its helpers."""
    found = {}
    for pid in pids:
        try:
            found[pid] = psutil.Process(pid)
        except psutil.Error:
            pass

    def below_holders(process):
        try:
            parent = process.ppid()
            while parent in found:
                if _name(found[parent]) not in _HOLDERS:
                    return False
                parent = found[parent].ppid()
        except psutil.Error:
            pass
        return True

    asked = [pid for pid, p in found.items()
             if _name(p) not in _HOLDERS and not _helper(p) and below_holders(p)]
    return asked or list(pids)          # nothing but shells: all of them


def terminate(pid, app):
    """Ask the app to close. Returns what forces it, to be called a bit later."""
    command = app.get('path', '')
    if 'steam' in window_names(app) and shutil.which(command.split()[0]):
        subprocess.Popen([command.split()[0], '-shutdown'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    found = process_ids(pid, app)
    processes = []
    for p in found:
        try:
            processes.append(psutil.Process(p))     # remembers which one it was, not just its number
        except psutil.Error:
            pass
    _signal(_to_ask(found), signal.SIGTERM)

    def force():
        # only what was there: the app may have been opened again meanwhile
        for process in processes:
            try:
                if process.is_running():
                    process.kill()
            except psutil.Error:
                pass
    return force


def close_keyboard():
    """The on-screen keyboard shown over an X11 app, which is its own program."""
    for p in psutil.process_iter(['cmdline']):
        if 'modules.keyboard.x11' in (p.info['cmdline'] or []):
            try:
                p.terminate()
            except psutil.Error:
                pass
