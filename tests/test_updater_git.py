import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modules import updater


class UpdaterGitTest(unittest.TestCase):
    """_apply_git on a clone, with a local repository in the place of GitHub."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.up, self.app = Path(tmp.name) / 'up', Path(tmp.name) / 'app'
        self.git(None, 'init', '-q', '-b', 'main', str(self.up))
        self.commit(self.up, 'one', '1')
        self.base = self.head(self.up)
        self.commit(self.up, 'two', '2', 'Two\n\nA line to remove')
        self.git(None, 'clone', '-q', str(self.up), str(self.app))
        self.old = self.head(self.app)
        real = updater._git

        def local(*args, **kw):
            return real(*[str(self.up) if a.startswith('https://') else a for a in args], **kw)
        for p in (mock.patch.object(updater, 'APP_DIR', self.app), mock.patch.object(updater, '_git', local)):
            p.start()
            self.addCleanup(p.stop)

    def git(self, repo, *args):
        where = ['-C', str(repo)] if repo else []
        return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *where, *args],
                              capture_output=True, text=True, check=True).stdout.strip()

    def head(self, repo):
        return self.git(repo, 'rev-parse', 'HEAD')

    def commit(self, repo, name, text, message='x'):
        (repo / name).write_text(text)
        self.git(repo, 'add', '-A')
        self.git(repo, 'commit', '-q', '-m', message)

    def rewrite(self, text='2'):
        self.git(self.up, 'reset', '-q', '--hard', self.base)
        self.commit(self.up, 'two', text, 'Two')

    def apply(self, tag='v9.0.0'):
        self.commit(self.up, 'three', tag)
        self.git(self.up, 'tag', tag)
        return updater._apply_git({'repo': 'a/b', 'tag': tag})

    def test_fast_forward_and_undo(self):
        undo = self.apply()
        self.assertEqual(self.head(self.app), self.head(self.up))
        undo()
        self.assertEqual(self.head(self.app), self.old)

    def test_rewritten_message(self):
        self.rewrite()
        self.git(self.app, 'update-ref', '-d', 'refs/remotes/origin/main')     # by its files alone
        undo = self.apply()
        self.assertEqual(self.head(self.app), self.head(self.up))
        undo()
        self.assertEqual(self.head(self.app), self.old)

    def test_rewritten_files_of_a_published_commit(self):
        self.rewrite('other')
        self.apply()
        self.assertEqual(self.head(self.app), self.head(self.up))

    def test_rewritten_after_an_update(self):
        self.apply()                # origin/main does not know this one
        self.rewrite('other')
        self.apply('v9.0.1')
        self.assertEqual(self.head(self.app), self.head(self.up))

    def test_own_commits_are_kept(self):
        self.commit(self.app, 'mine', 'm')
        mine = self.head(self.app)
        for rewritten in (False, True):
            if rewritten:
                self.rewrite()
            with self.assertRaises(updater.LocalCommits):
                self.apply(f'v9.0.{int(rewritten)}')
            self.assertEqual(self.head(self.app), mine)

    def test_untracked_file_in_the_way_is_kept(self):
        self.rewrite()
        (self.app / 'three').write_text('mine')
        with self.assertRaises(subprocess.SubprocessError):
            self.apply()
        self.assertEqual((self.app / 'three').read_text(), 'mine')
        self.assertEqual(self.head(self.app), self.old)


if __name__ == '__main__':
    unittest.main()
