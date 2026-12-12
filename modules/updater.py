"""
Self update from GitHub releases. No Qt here: every call blocks, so the
launcher runs them in a worker thread.

version.json (written by the release workflow) says what is installed and which
repository it comes from. A git clone is moved to the release tag unless it has
commits of its own; a downloaded release is overwritten with the new package. Then the installer runs
again, and the previous version is put back if it fails.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

import requests

from modules import update_progress

APP_DIR = Path(__file__).resolve().parent.parent
VERSION_FILE = APP_DIR / 'version.json'
MANIFEST = '.release-files'
PACKAGE_ROOT = 'freetvlauncher'
# changes here need "install.sh --system" (sudo), which cannot run unattended
SYSTEM_DIRS = ('system/systemd/system', 'system/polkit', 'system/udev', 'system/updates')
# the last release installed in a git clone: known to be published, whatever happens upstream
INSTALLED_REF = 'refs/freetvlauncher/installed'
SYSTEM_SERVICE = Path('/etc/systemd/system/freetvlauncher-remote-home.service')


class LocalCommits(RuntimeError):
    """The clone has commits of its own: updating would lose them."""


def info():
    try:
        return json.loads(VERSION_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def current():
    return info().get('version', '0.0.0')


def short_notes(text):
    """Release text as one short line."""
    text = ' '.join(str(text or '').split())
    return text if len(text) <= 200 else text[:199].rstrip() + '…'


def parse(version):
    """(major, minor, patch), or None."""
    parts = str(version).lstrip('v').split('.')
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def _git(*args, timeout=120):
    r = subprocess.run(['git', '-C', str(APP_DIR), *args], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:       # with git's own words, for the log
        raise subprocess.SubprocessError(f'git {args[0]}: {r.stderr.strip()[-500:] or r.returncode}')
    return r.stdout.strip()


def is_clone():
    return (APP_DIR / '.git').exists()


def local_changes():
    """True for a working copy that must not be touched: another branch or edited files."""
    if not is_clone():
        return False
    try:
        branch = _git('rev-parse', '--abbrev-ref', 'HEAD')
        return branch not in ('main', 'HEAD') or bool(_git('status', '--porcelain', '--untracked-files=no'))
    except (OSError, subprocess.SubprocessError):
        return True


def latest():
    """The newest release if it is newer than this one, else None."""
    repo = info().get('repo')
    if not repo:
        return None
    r = requests.get(f'https://api.github.com/repos/{repo}/releases/latest',
                     headers={'Accept': 'application/vnd.github+json'}, timeout=20)
    if r.status_code == 404:        # nothing published yet
        return None
    r.raise_for_status()
    data = r.json()
    tag = data.get('tag_name', '')
    new = parse(tag)
    if not new or new <= (parse(current()) or (0, 0, 0)):
        return None
    return {'version': tag.lstrip('v'), 'tag': tag, 'repo': repo,
            'notes': short_notes(data.get('body')),
            'assets': {a['name']: a['browser_download_url'] for a in data.get('assets', [])}}


def pending_system_updates():
    """Root scripts of this version that have not run, on a computer with the system
    services. They need the user's password."""
    if not SYSTEM_SERVICE.exists():
        return []
    try:
        out = subprocess.run(['bash', str(APP_DIR / 'scripts' / 'run-updates.sh'), 'pending-system'],
                             capture_output=True, text=True, timeout=30, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return out.split()


def _system_digest():
    h = hashlib.sha256()
    for d in SYSTEM_DIRS:
        for f in sorted((APP_DIR / d).glob('*')):
            h.update(f.name.encode() + f.read_bytes())
    return h.hexdigest()


def _run_installer(*args, progress=None):
    # the launcher runs inside the venv; the installer wants the system Python
    env = dict(os.environ)
    venv = env.pop('VIRTUAL_ENV', None)
    if venv:
        env['PATH'] = os.pathsep.join(p for p in env.get('PATH', '').split(os.pathsep)
                                      if p != os.path.join(venv, 'bin'))
    def read(output):
        percent = update_progress.parse_installer(output)
        if progress and percent:
            progress(percent)

    code, output = update_progress.run(['bash', str(APP_DIR / 'scripts' / 'install.sh'), *args], read,
                                       timeout=1800, env=env)
    if code != 0:
        raise RuntimeError(f'installer failed: {output[-500:]}')


def _is_ancestor(old, new):
    code = subprocess.run(['git', '-C', str(APP_DIR), 'merge-base', '--is-ancestor', old, new],
                          capture_output=True, timeout=120).returncode
    return code == 0            # 1: no, 128: one of them does not exist


def _nothing_of_its_own(target):
    """With the history of the repository rewritten, HEAD is not in the release.
    True if it can be left behind without losing work: the release went through
    these very files, or HEAD was itself published."""
    if _git('rev-parse', 'HEAD^{tree}') in _git('log', '--format=%T', target).split():
        return True
    return any(_is_ancestor('HEAD', ref) for ref in ('refs/remotes/origin/main', INSTALLED_REF))


def _apply_git(release):
    old = _git('rev-parse', 'HEAD')
    _git('fetch', '--quiet', '--no-tags', f"https://github.com/{release['repo']}.git",
         f"refs/tags/{release['tag']}")
    target = _git('rev-parse', 'FETCH_HEAD^{commit}')
    if _is_ancestor(old, target):
        _git('merge', '--quiet', '--ff-only', target)
    elif _nothing_of_its_own(target):
        _git('reset', '--quiet', '--keep', target)      # fails rather than lose edited files
    else:
        raise LocalCommits(f'{old[:7]} has commits that are not in {release["tag"]}')
    _git('update-ref', INSTALLED_REF, target)
    return lambda: _git('reset', '--quiet', '--keep', old)


def _download(url, dest):
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(dest, 'wb') as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)


def _manifest(root):
    try:
        names = (root / MANIFEST).read_text(encoding='utf-8').splitlines()
    except OSError:
        return set()
    return {n for n in names if n and not Path(n).is_absolute() and '..' not in Path(n).parts}


def _replace(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + '.new')
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


def install_tree(new, backup):
    """Copy the unpacked release `new` over the app, dropping files it no longer
    has. Returns a function that puts the previous files back."""
    files = _manifest(new)
    if 'version.json' not in files:
        raise RuntimeError('incomplete package')
    files.add(MANIFEST)
    stale = _manifest(APP_DIR) - files
    saved, added = [], []

    def undo():
        for name in saved:
            _replace(backup / name, APP_DIR / name)
        for name in added:
            (APP_DIR / name).unlink(missing_ok=True)

    try:
        for name in sorted(files | stale):
            dst = APP_DIR / name
            if dst.is_file():
                _replace(dst, backup / name)
                saved.append(name)
            elif name in files:
                added.append(name)
            if name in files:
                _replace(new / name, dst)
            else:
                dst.unlink(missing_ok=True)
    except Exception:
        undo()
        raise
    return undo


def _apply_package(release, tmp):
    name = f"{PACKAGE_ROOT}-{release['version']}.tar.gz"
    assets = release['assets']
    if name not in assets or name + '.sha256' not in assets:
        raise RuntimeError('release without package')
    package, checksum = tmp / name, tmp / (name + '.sha256')
    _download(assets[name], package)
    _download(assets[name + '.sha256'], checksum)
    if hashlib.sha256(package.read_bytes()).hexdigest() != checksum.read_text().split()[0]:
        raise RuntimeError('checksum mismatch')
    with tarfile.open(package) as tar:
        tar.extractall(tmp / 'new', filter='data')
    return install_tree(tmp / 'new' / PACKAGE_ROOT, tmp / 'backup')


def install_system(progress=None):
    """System services, as root: the desktop asks for the password. Raises
    if it is refused or fails."""
    _run_installer('--system', progress=progress)


def install(release, progress=None):
    """Install `release`. Returns True if the system services changed too."""
    before = _system_digest()
    if progress:
        progress(0)
    with tempfile.TemporaryDirectory(prefix='freetvlauncher-update-') as tmp:
        undo = _apply_git(release) if is_clone() else _apply_package(release, Path(tmp))
        if progress:
            progress(15)        # downloaded
        try:
            _run_installer(progress=progress)
        except Exception:
            undo()
            raise
    return _system_digest() != before
