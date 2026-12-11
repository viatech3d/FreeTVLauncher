import subprocess
import unittest
from unittest import mock

from modules.atv import services


def result(text):
    return subprocess.CompletedProcess([], 0, stdout=text)


class VolumeTest(unittest.TestCase):
    def test_reads_wpctl(self):
        with mock.patch.object(services.subprocess, 'run', return_value=result('Volume: 0.45 [MUTED]\n')):
            self.assertEqual(services.Volume.get(), (45, True))

    def test_falls_back_to_pactl_untranslated(self):
        def run(cmd, **kw):
            if cmd[0] == 'wpctl':
                raise FileNotFoundError
            self.assertEqual(kw['env']['LC_ALL'], 'C')
            return result('Volume: front-left: 19661 / 30% / -31 dB\n' if 'get-sink-volume' in cmd else 'Mute: no\n')
        with mock.patch.object(services.subprocess, 'run', run):
            self.assertEqual(services.Volume.get(), (30, False))


class WatcherTest(unittest.TestCase):
    def watch(self, lines, readings):
        """Levels reported for those pactl events."""
        seen = []
        watcher = services.VolumeWatcher.__new__(services.VolumeWatcher)
        watcher._stop = mock.Mock()
        watcher._stop.is_set.side_effect = [False, True]
        watcher.changed = mock.Mock()
        watcher.changed.emit = lambda *a: seen.append(a)
        proc = mock.Mock(stdout=iter(lines))
        with mock.patch.object(services.subprocess, 'Popen', return_value=proc), \
                mock.patch.object(services.VolumeWatcher, '_read', side_effect=readings):
            watcher._loop()
        return seen

    def test_reports_changes_once(self):
        change = "Event 'change' on sink #1\n"
        seen = self.watch([change, change], [('a', (50, False)), ('a', (55, False)), ('a', (55, False))])
        self.assertEqual(seen, [(55, False)])

    def test_ignores_other_events(self):
        seen = self.watch(["Event 'change' on sink-input #3\n", "Event 'new' on client #4\n"], [('a', (50, False))])
        self.assertEqual(seen, [])

    def test_switching_the_output_is_not_a_change(self):
        seen = self.watch(["Event 'change' on server #0\n"], [('a', (50, False)), ('b', (80, False))])
        self.assertEqual(seen, [])
