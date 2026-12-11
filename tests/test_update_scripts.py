import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class UpdateScriptsTest(unittest.TestCase):
    """run-updates.sh in a copy of the app, with its own config folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Path(tmp.name) / 'my app'            # with a space, as a user may have
        (self.app / 'scripts' / 'updates').mkdir(parents=True)
        (self.app / 'system' / 'updates').mkdir(parents=True)
        shutil.copy(ROOT / 'scripts' / 'run-updates.sh', self.app / 'scripts')
        self.config = Path(tmp.name) / 'config'
        self.log = Path(tmp.name) / 'log'

    def add(self, name, command=None, folder='scripts'):
        (self.app / folder / 'updates' / name).write_text(command or f'echo {name} >> "{self.log}"\n')

    def run_updates(self, *args):
        env = dict(os.environ, XDG_CONFIG_HOME=str(self.config))
        return subprocess.run(['bash', str(self.app / 'scripts' / 'run-updates.sh'), *args],
                              capture_output=True, text=True, env=env)

    def ran(self):
        return self.log.read_text().split() if self.log.exists() else []

    def test_nothing_to_run(self):
        self.assertEqual(self.run_updates('user').returncode, 0)
        self.assertEqual(self.run_updates('pending-system').stdout, '')

    def test_each_once_in_order(self):
        self.add('002-b.sh')
        self.add('001-a.sh')
        self.run_updates('user')
        self.run_updates('user')
        self.assertEqual(self.ran(), ['001-a.sh', '002-b.sh'])
        self.add('003-c.sh')
        self.run_updates('user')
        self.assertEqual(self.ran(), ['001-a.sh', '002-b.sh', '003-c.sh'])

    def test_a_failure_stops_and_is_tried_again(self):
        self.add('001-a.sh', 'exit 1\n')
        self.add('002-b.sh')
        self.assertNotEqual(self.run_updates('user').returncode, 0)
        self.assertEqual(self.ran(), [])
        self.add('001-a.sh')
        self.assertEqual(self.run_updates('user').returncode, 0)
        self.assertEqual(self.ran(), ['001-a.sh', '002-b.sh'])

    def test_knows_the_app_folder(self):
        self.add('001-a.sh', f'echo "$APPDIR" > "{self.log}"\n')
        self.run_updates('user')
        self.assertEqual(self.log.read_text().strip(), str(self.app))

    def test_root_ones_wait_until_noted(self):
        self.add('001-root.sh', folder='system')
        self.run_updates('user')
        self.assertEqual(self.ran(), [])
        self.assertEqual(self.run_updates('pending-system').stdout.split(), ['001-root.sh'])
        self.run_updates('done-system', '001-root.sh')
        self.assertEqual(self.run_updates('pending-system').stdout, '')


if __name__ == '__main__':
    unittest.main()
