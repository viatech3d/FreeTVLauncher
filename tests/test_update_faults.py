import errno
import fcntl
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from modules import update_progress, updater

ROOT = Path(__file__).resolve().parent.parent
RECOVER = ROOT / 'scripts' / 'recover-update.sh'


def full_disk(*args, **kw):
    raise OSError(errno.ENOSPC, 'No space left on device')


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.app = self.tmp / 'my app'
        self.patch(updater, 'APP_DIR', self.app)

    def patch(self, *args, **kw):
        p = mock.patch.object(*args, **kw)
        self.addCleanup(p.stop)
        return p.start()

    def recover(self, *args):
        r = subprocess.run(['bash', str(self.app / 'scripts' / 'recover-update.sh'), *args],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def cut_while_deleting(self, mode, prepare, check):
        """Kill recover-update.sh `mode` after each file it deletes, in both orders, and
        start again: `check` is called with the app as the next start leaves it."""
        folder = self.tmp / 'bin'
        folder.mkdir()
        rm = folder / 'rm'
        rm.write_text('''#!/bin/bash
for path in "$@"; do
    case "$path" in -*) continue ;; esac
    [ -e "$path" ] || continue
    while IFS= read -r one; do
        left=$(cat "$CUT")
        [ "$left" -gt 0 ] || { kill -9 $PPID; exit 1; }
        echo $((left - 1)) > "$CUT"
        if [ -d "$one" ]; then /bin/rm -rf "$one"; else /bin/rm -f "$one"; fi
    done < <(find "$path" ! -type d | sort $ORDER; echo "$path")
done
''')
        rm.chmod(0o755)
        cut = self.tmp / 'cut'
        for order in ('', '-r'):
            for limit in range(60):
                shutil.rmtree(self.app, ignore_errors=True)
                prepare()
                cut.write_text(str(limit))
                env = dict(os.environ, PATH=f'{folder}:{os.environ["PATH"]}', CUT=str(cut), ORDER=order)
                code = subprocess.run(['bash', str(self.app / 'scripts' / 'recover-update.sh'), mode],
                                      capture_output=True, env=env, timeout=60).returncode
                with self.subTest(mode=mode, order=order, deleted=limit):
                    self.recover('start')
                    check()
                if code == 0:
                    break
            self.assertEqual(code, 0)
            self.assertGreater(limit, 0)

    def installer(self, body=''):
        """The text of an install.sh that notes each run."""
        return f'echo "$(cat "{self.app}/version.json")" >> "{self.tmp}/installed"\n{body}\n'

    def installed(self):
        log = self.tmp / 'installed'
        return [json.loads(line)['version'] for line in log.read_text().splitlines()] if log.exists() else []


class GitTest(Base):
    """An update of a clone that ends half way."""

    def setUp(self):
        super().setUp()
        self.up = self.tmp / 'up'
        self.git(None, 'init', '-q', '-b', 'main', str(self.up))
        (self.up / 'scripts').mkdir()
        shutil.copy(RECOVER, self.up / 'scripts')
        (self.up / 'scripts' / 'install.sh').write_text(self.installer())
        self.write(self.up, {'version.json': '{"version": "1.0.0"}', 'a.py': 'a1', 'b.py': 'b1', 'gone.py': 'g',
                             'mine.py': 'm1'})
        self.commit()
        self.git(None, 'clone', '-q', str(self.up), str(self.app))
        self.old = self.git(self.app, 'rev-parse', 'HEAD')
        self.write(self.up, {'version.json': '{"version": "2.0.0"}', 'a.py': 'a2', 'b.py': 'b2', 'new.py': 'n'})
        (self.up / 'gone.py').unlink()
        self.commit()
        self.git(self.up, 'tag', 'v2.0.0')
        self.new = self.git(self.up, 'rev-parse', 'HEAD')
        real = updater._git
        self.patch(updater, '_git', lambda *a, **kw: real(
            *[str(self.up) if x.startswith('https://') else x for x in a], **kw))
        self.release = {'repo': 'a/b', 'tag': 'v2.0.0', 'version': '2.0.0'}

    def git(self, repo, *args):
        where = ['-C', str(repo)] if repo else []
        return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *where, *args],
                              capture_output=True, text=True, check=True).stdout.strip()

    def commit(self):
        self.git(self.up, 'add', '-A')
        self.git(self.up, 'commit', '-q', '-m', 'x')

    def write(self, folder, files):
        for name, text in files.items():
            (folder / name).write_text(text)

    def mark(self):
        self.git(self.app, 'fetch', '-q', str(self.up), 'main')
        state = self.app / '.git' / 'freetvlauncher-update'
        state.mkdir()
        (state / 'commits').write_text(f'{self.old} {self.new}\n')

    def assertOld(self, changes=''):
        self.assertEqual(self.git(self.app, 'rev-parse', 'HEAD'), self.old)
        self.assertEqual(self.git(self.app, 'status', '--porcelain'), changes)
        self.assertEqual((self.app / 'a.py').read_text(), 'a1')
        self.assertFalse((self.app / '.git' / 'freetvlauncher-update').exists())

    def test_killed_while_writing_the_files(self):
        self.mark()
        self.write(self.app, {'a.py': 'a2', 'new.py': 'n'})         # the rest never came
        (self.app / 'gone.py').unlink()
        (self.app / 'b.py').write_text('')
        (self.app / '.git' / 'index.lock').write_text('')
        self.recover('start')
        self.assertOld()
        self.assertEqual(self.installed(), ['1.0.0'])

    def test_killed_during_the_installer(self):
        self.mark()
        self.git(self.app, 'merge', '-q', '--ff-only', self.new)
        self.recover('start')
        self.assertOld()

    def test_a_broken_index(self):
        self.mark()
        (self.app / '.git' / 'index').write_bytes(b'')
        self.write(self.app, {'a.py': 'a2'})
        self.recover('start')
        self.assertOld()
        self.mark()
        (self.app / '.git' / 'index').write_bytes(b'\0' * 64)
        self.recover('start')
        self.assertOld()

    def test_edited_files_stay(self):
        self.mark()
        self.write(self.app, {'a.py': 'a2', 'mine.py': 'my change', 'notes.txt': 'n'})
        self.recover('start')
        self.assertOld('M mine.py\n?? notes.txt')
        self.assertEqual((self.app / 'mine.py').read_text(), 'my change')

    def test_a_file_edited_after_the_cut_is_kept_apart(self):
        self.mark()
        self.git(self.app, 'merge', '-q', '--ff-only', self.new)
        (self.app / 'a.py').write_text('my change')
        (self.app / 'gone.py').write_text('mine too')
        out = self.recover('start')
        self.assertOld()
        kept = {p.name: p for p in (self.app / '.git' / 'freetvlauncher-edited').rglob('*') if p.is_file()}
        self.assertEqual({name: p.read_text() for name, p in kept.items()},
                         {'a.py': 'my change', 'gone.py': 'mine too'})
        for path in kept.values():
            self.assertIn(str(path), out)

    def test_where_edited_files_are_is_said_by_the_updater_too(self):
        self.mark()
        (self.app / 'a.py').write_text('my change')
        with mock.patch('builtins.print') as said:
            updater._undo()
        self.assertIn('freetvlauncher-edited', str(said.call_args_list))

    def test_a_new_file_half_written_is_not_in_the_way(self):
        self.git(self.app, 'fetch', '-q', str(self.up), 'main')
        (self.up / 'new.py').write_text('a longer one')
        self.commit()
        self.new = self.git(self.up, 'rev-parse', 'HEAD')
        self.mark()
        (self.app / 'new.py').write_text('a lon')
        self.recover('start')
        self.assertOld()

    def test_cut_while_deleting(self):
        def prepare():
            self.git(None, 'clone', '-q', str(self.up), str(self.app))
            self.git(self.app, 'reset', '-q', '--hard', self.old)
            self.mark()
            self.git(self.app, 'merge', '-q', '--ff-only', self.new)

        def check():
            self.assertEqual(self.git(self.app, 'status', '--porcelain'), '')
            self.assertIn(self.git(self.app, 'rev-parse', 'HEAD'), (self.old, self.new))
            self.assertFalse((self.app / '.git' / 'freetvlauncher-update').exists())
        for mode in ('done', 'undo'):
            shutil.rmtree(self.tmp / 'bin', ignore_errors=True)
            self.cut_while_deleting(mode, prepare, check)

    def test_nothing_to_undo(self):
        self.recover('start')
        self.assertEqual(self.installed(), [])
        self.mark()                                     # moved by hand to another version
        (self.app / 'a.py').write_text('a3')
        self.git(self.app, 'commit', '-qam', 'own')
        head = self.git(self.app, 'rev-parse', 'HEAD')
        self.recover('undo')
        self.assertEqual(self.git(self.app, 'rev-parse', 'HEAD'), head)
        self.assertEqual((self.app / 'a.py').read_text(), 'a3')

    def test_an_update_under_way_is_let_be(self):
        self.mark()
        self.write(self.app, {'a.py': 'a2'})
        fd = os.open(self.app, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.recover('start')
        self.assertEqual((self.app / 'a.py').read_text(), 'a2')

    def test_an_edited_file_the_update_changes(self):
        (self.app / 'a.py').write_text('my change')
        with self.assertRaises(Exception):
            updater.install(self.release)
        self.assertEqual((self.app / 'a.py').read_text(), 'my change')
        self.assertEqual((self.app / 'b.py').read_text(), 'b1')
        self.assertEqual(self.git(self.app, 'rev-parse', 'HEAD'), self.old)

    def test_a_failure_after_the_files_are_in(self):
        real = updater._git

        def failing(*args, **kw):
            if args[0] == 'update-ref':
                full_disk()
            return real(*args, **kw)
        with mock.patch.object(updater, '_git', failing), self.assertRaises(OSError):
            updater.install(self.release)
        self.assertOld()

    def test_the_installer_fails(self):
        (self.up / 'scripts' / 'install.sh').write_text(self.installer('exit 1'))
        self.commit()
        self.git(self.up, 'tag', '-f', 'v2.0.0')
        with self.assertRaisesRegex(RuntimeError, 'installer failed'):
            updater.install(self.release)
        self.assertOld()
        # what it had changed outside the folder is put back too
        self.assertEqual(self.installed(), ['2.0.0', '1.0.0'])

    def test_one_at_a_time(self):
        fd = os.open(self.app, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        with self.assertRaises(RuntimeError):
            updater.install(self.release)
        self.assertEqual(self.git(self.app, 'rev-parse', 'HEAD'), self.old)
        self.assertEqual(self.installed(), [])

    def test_a_good_one(self):
        (self.up / 'scripts' / 'install.sh').write_text(
            self.installer(f'bash "{self.app}/scripts/recover-update.sh" done'))
        self.commit()
        self.git(self.up, 'tag', '-f', 'v2.0.0')
        updater.install(self.release)
        self.recover('start')
        self.assertEqual((self.app / 'a.py').read_text(), 'a2')
        self.assertEqual(self.installed(), ['2.0.0'])


class PackageTest(Base):
    """The same with a downloaded release."""

    def setUp(self):
        super().setUp()
        self.fill(self.app, '1.0.0', {'a.py': 'a1', 'b.py': 'b1', 'gone.py': 'g'})
        (self.app / 'notes.txt').write_text('mine')

    def fill(self, folder, version, files):
        (folder / 'scripts').mkdir(parents=True)
        shutil.copy(RECOVER, folder / 'scripts')
        files = dict(files, **{'version.json': json.dumps({'version': version}),
                               'scripts/install.sh': self.installer()})
        for name, text in files.items():
            (folder / name).write_text(text)
        names = sorted([*files, 'scripts/recover-update.sh'])
        (folder / updater.MANIFEST).write_text('\n'.join(names) + '\n')

    def install_tree(self):
        state = self.app / '.update'
        new = state / 'new' / 'freetvlauncher'
        self.fill(new, '2.0.0', {'a.py': 'a2', 'b.py': 'b2', 'new.py': 'n'})
        return updater.install_tree(new, state)

    def assertOld(self):
        self.assertEqual(updater.json.loads((self.app / 'version.json').read_text())['version'], '1.0.0')
        self.assertEqual([(self.app / n).read_text() for n in ('a.py', 'b.py', 'gone.py', 'notes.txt')],
                         ['a1', 'b1', 'g', 'mine'])
        self.assertFalse((self.app / 'new.py').exists())
        self.assertNotIn('new.py', (self.app / updater.MANIFEST).read_text())

    def test_in_and_back(self):
        undo = self.install_tree()
        self.assertEqual((self.app / 'a.py').read_text(), 'a2')
        self.assertFalse((self.app / 'gone.py').exists())
        undo()
        self.assertOld()
        self.assertFalse((self.app / '.update').exists())

    def test_killed_at_any_file(self):
        class Killed(BaseException):
            pass
        for limit in range(8):
            real, left = os.replace, [limit]

            def replace(*args):
                if not left[0]:
                    raise Killed
                left[0] -= 1
                real(*args)
            with self.subTest(files=limit):
                with mock.patch.object(os, 'replace', replace):
                    try:
                        self.install_tree()
                    except Killed:
                        pass
                self.recover('start')
                self.assertOld()
                self.assertFalse((self.app / '.update').exists())

    def test_the_launcher_starts_with_the_previous_version(self):
        shutil.copy(ROOT / 'scripts' / 'launcher.sh', self.app / 'scripts')
        (self.app / 'venv' / 'bin').mkdir(parents=True)
        (self.app / 'venv' / 'bin' / 'activate').touch()
        (self.app / 'FreeTVLauncher.py').write_text('print(open("a.py").read(), open("b.py").read())')
        self.install_tree()
        (self.app / 'b.py').write_text('')
        r = subprocess.run(['bash', str(self.app / 'scripts' / 'launcher.sh')], capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.stdout.splitlines()[-1], 'a1 b1', r.stderr)

    def test_undoing_is_cut_too(self):
        self.install_tree()
        old = self.app / '.update' / 'old'
        os.replace(old / 'a.py', self.app / 'a.py')
        self.recover('start')
        self.assertOld()

    def test_a_full_disk(self):
        """Full from the third file on, and still so when it is undone."""
        real, left = shutil.copy2, [3]

        def copy2(*args, **kw):
            if not left[0]:
                full_disk()
            left[0] -= 1
            return real(*args, **kw)
        with mock.patch.object(shutil, 'copy2', copy2), self.assertRaises(OSError):
            self.install_tree()
        self.assertOld()

    def test_cut_while_deleting(self):
        def prepare():
            self.fill(self.app, '1.0.0', {'a.py': 'a1', 'b.py': 'b1', 'gone.py': 'g'})
            (self.app / 'notes.txt').write_text('mine')
            self.install_tree()

        def check():
            files = {n: (self.app / n).read_text() for n in ('a.py', 'b.py', 'gone.py', 'new.py')
                     if (self.app / n).exists()}
            version = json.loads((self.app / 'version.json').read_text())['version']
            self.assertEqual(files, {'1.0.0': {'a.py': 'a1', 'b.py': 'b1', 'gone.py': 'g'},
                                     '2.0.0': {'a.py': 'a2', 'b.py': 'b2', 'new.py': 'n'}}[version])
            self.assertFalse((self.app / '.update').exists())
        for mode in ('done', 'undo'):
            shutil.rmtree(self.tmp / 'bin', ignore_errors=True)
            self.cut_while_deleting(mode, prepare, check)

    def test_the_mark_without_the_files(self):
        self.install_tree()
        shutil.rmtree(self.app / '.update' / 'old')
        self.recover('start')
        self.assertFalse((self.app / '.update').exists())
        self.assertEqual((self.app / 'a.py').read_text(), 'a2')
        self.assertTrue((self.app / 'new.py').exists())
        updater._undo()                                 # nothing in the way of the next one

    def test_another_version_by_hand(self):
        self.install_tree()
        (self.app / 'version.json').write_text('{"version": "3.0.0"}')
        self.recover('start')
        self.assertEqual((self.app / 'a.py').read_text(), 'a2')
        self.assertFalse((self.app / '.update').exists())


class RunTest(unittest.TestCase):
    def test_the_time_limit_ends_what_it_started_too(self):
        for terminal in (False, True):
            with self.subTest(terminal=terminal):
                start = time.monotonic()
                code, _output = update_progress.run(['bash', '-c', 'sleep 8; echo x'], lambda _text: None, 0.5,
                                                    terminal=terminal)
                self.assertLess(time.monotonic() - start, 5)
                self.assertNotEqual(code, 0)
