import os
import subprocess
import unittest

import psutil

from modules import running


class RunningTest(unittest.TestCase):
    def test_names_of_a_flatpak_window(self):
        app = {'path': '/usr/bin/flatpak run --branch=stable --command=startvacuumtube '
                       '--file-forwarding rocks.shy.VacuumTube @@u  @@'}
        self.assertEqual(running.window_names(app), ['rocks.shy.vacuumtube', 'startvacuumtube'])

    def test_wrappers_are_not_names(self):
        self.assertEqual(running.window_names({'path': 'bash /opt/x/start.sh'}), [])
        self.assertEqual(running.window_names({'path': '/snap/bin/firefox'}), ['firefox'])

    def test_close_one_session_only(self):
        first, second = (subprocess.Popen('sleep 30; true', shell=True, start_new_session=True) for _ in range(2))
        self.addCleanup(second.kill)
        self.assertIn(first.pid, running.process_ids(first.pid, {'path': 'sleep 30'}))
        running.terminate(first.pid, {'path': 'sleep 30'})
        first.wait(5)
        self.assertFalse(running.alive(first.pid))
        self.assertTrue(running.alive(second.pid))
        running.terminate(second.pid, {'path': 'sleep 30'})
        second.wait(5)

    def test_freeze_and_thaw(self):
        proc = subprocess.Popen(['sleep', '30'], start_new_session=True)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        stopped = running.freeze(proc.pid, {'path': 'sleep 30'})
        os.waitpid(proc.pid, os.WUNTRACED)
        self.assertEqual(psutil.Process(proc.pid).status(), psutil.STATUS_STOPPED)
        self.assertTrue(running.alive(proc.pid))
        running.thaw(stopped)
        os.waitpid(proc.pid, os.WCONTINUED)
        self.assertNotEqual(psutil.Process(proc.pid).status(), psutil.STATUS_STOPPED)
