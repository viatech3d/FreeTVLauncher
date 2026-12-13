"""
Apps that must never run twice, the launcher among them.

VacuumTube takes no single-instance lock: a second copy starts happily, but
Chromium's profile (localStorage, where the Google sign-in lives) is locked by
the first one, so the new window shows up signed out. A copy can outlive the
launcher's tracking (the launcher got the focus back while it was still
running, or the launcher was restarted), so look for it right before launching
and close it first.
"""
import os
import signal
import socket
import subprocess
import time

from modules.atv.services import runtime_dir

# flatpak application id -> name of its main executable
APPS = {'rocks.shy.VacuumTube': 'vacuumtube'}


def _pids(app_id):
    """Every process of every running instance (flatpak puts each in a scope)."""
    marker = f'app-flatpak-{app_id}-'
    found = []
    for name in os.listdir('/proc'):
        if not name.isdigit():
            continue
        try:
            with open(f'/proc/{name}/cgroup') as f:
                if marker not in f.read():
                    continue
            # a zombie is already gone as far as the profile lock is concerned
            with open(f'/proc/{name}/stat') as f:
                if f.read().rsplit(')', 1)[1].split()[0] == 'Z':
                    continue
        except OSError:
            continue
        found.append(int(name))
    return found


def _is_main(pid, exe):
    try:
        with open(f'/proc/{pid}/cmdline', 'rb') as f:
            args = f.read().split(b'\0')
    except OSError:
        return False
    # Chromium rewrites the argv of its children into one space-separated string
    line = b' '.join(args)
    return os.path.basename(line.split(b' ')[0]) == exe.encode() and b'--type=' not in line


def _wait_gone(app_id, seconds):
    end = time.monotonic() + seconds
    while _pids(app_id):
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)
    return True


def close_leftovers(command):
    """Close running instances of the single-instance app that `command` starts.

    SIGTERM goes to the app itself so it can save its session; `flatpak kill`
    (SIGKILL) is only the last resort.
    """
    for app_id, exe in APPS.items():
        if app_id not in command:
            continue
        pids = _pids(app_id)
        if not pids:
            continue
        print(f"   Closing a previous {app_id} still running")
        for pid in pids:
            if _is_main(pid, exe):
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
        for pid in pids:                    # frozen, it would not get to close
            try:
                os.kill(pid, signal.SIGCONT)
            except OSError:
                pass
        if _wait_gone(app_id, 4):
            continue
        print(f"   {app_id} did not exit, killing it")
        try:
            subprocess.run(['flatpak', 'kill', app_id], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=3)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"   Cleanup warning: {e}")
        _wait_gone(app_id, 2)


def show_running(path=None, timeout=3):
    """Ask the launcher already running to come to the front. False if there is none."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(path or runtime_dir() / 'freetvlauncher.sock'))
        s.sendall(b'show\n')
        return bool(s.recv(64))             # a hung one does not answer
    except OSError:
        return False
    finally:
        s.close()
