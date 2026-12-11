import unittest
from unittest import mock

from modules import updater


class InstallSystemTest(unittest.TestCase):
    def run_installer(self, code, output='', progress=None):
        def fake(cmd, on_output, timeout, **popen):
            on_output(output)
            return code, output

        with mock.patch.object(updater.update_progress, 'run', side_effect=fake) as run:
            updater.install_system(progress)
        return run

    def test_runs_the_installer_without_a_terminal(self):
        run = self.run_installer(0)
        self.assertEqual(run.call_args.args[0][-1], '--system')
        self.assertNotIn('terminal', run.call_args.kwargs)

    def test_a_refused_password_is_an_error(self):
        with self.assertRaises(RuntimeError):
            self.run_installer(126)

    def test_reports_the_step(self):
        seen = []
        self.run_installer(0, 'Python\nDependencies\n', seen.append)
        self.assertEqual(seen, [35])
