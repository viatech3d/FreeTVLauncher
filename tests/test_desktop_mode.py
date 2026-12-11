import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from modules import app_window, window
from modules.atv import single_instance


class SecondStartTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'sock'

    def test_none_running(self):
        self.assertFalse(single_instance.show_running(self.path))

    def test_asks_the_running_one_to_show(self):
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(server.close)
        server.bind(str(self.path))
        server.listen(1)
        got = []

        def serve():
            c, _ = server.accept()
            with c:
                got.append(c.recv(64))
                c.sendall(b'ok\n')
        t = threading.Thread(target=serve)
        t.start()
        self.assertTrue(single_instance.show_running(self.path))
        t.join(2)
        self.assertEqual(got, [b'show\n'])

    def test_a_hung_one_does_not_count(self):
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(server.close)
        server.bind(str(self.path))
        server.listen(1)
        self.assertFalse(single_instance.show_running(self.path, timeout=0.2))


class ComingBackTest(unittest.TestCase):
    def test_not_pulled_back_in_desktop_mode(self):
        win = mock.Mock(desktop_open=True)
        with mock.patch.object(window.QTimer, 'singleShot', side_effect=lambda ms, fn: fn()):
            window.bring_back(win)
        win.activateWindow.assert_not_called()
        win.show.assert_not_called()

    def test_minimizes_with_a_kwin_script(self):
        with mock.patch.object(app_window, '_run_script', return_value=True) as run:
            app_window.show_desktop()
        self.assertIn('minimized = true', Path(run.call_args.args[0]).read_text())


if __name__ == '__main__':
    unittest.main()
