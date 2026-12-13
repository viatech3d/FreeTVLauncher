import shlex
import time
import unittest
from unittest import mock

import FreeTVLauncher as main
from FreeTVLauncher import FreeTVLauncher as Launcher
from modules.cast.receiver import Receiver, State, identity

FLATPAK = '/usr/bin/flatpak run --command=startvacuumtube --file-forwarding rocks.shy.VacuumTube'
CODE = {'pairingCode': 'abc-1', 'theme': 'cl'}


class CommandTest(unittest.TestCase):
    def test_the_link_is_a_single_argument(self):
        for path, where in ((FLATPAK, -1), (FLATPAK + ' @@u  @@', -2), (FLATPAK + ' @@u @@', -2),
                            ('"/opt/My Apps/VacuumTube.AppImage"', -1)):
            for link in ('v=abc&theme=cl', "';touch /tmp/x;'", '$(id) `id` "x" \\1'):
                command = Launcher.youtube_command({'path': path}, link)
                self.assertEqual(shlex.split(command)[where], link, command)


class CastTest(unittest.TestCase):
    def setUp(self):
        self.app = {'name': 'YouTube', 'path': FLATPAK}
        L = self.L = mock.MagicMock(locked=False, desktop_open=False, session_ending=False, inputs_enabled=True,
                                    running={}, frozen={}, front=None, cast_pid=None, _cast_since=0.0, _cast_next=None)
        L.can_cast = True
        L.youtube_app.return_value = self.app
        L.youtube_command = Launcher.youtube_command
        L._cast_on_screen = lambda: Launcher._cast_on_screen(L)
        L.cast_youtube = lambda p: Launcher.cast_youtube(L, p)

        def launch(app, **_):
            L.running[50], L.front, L.inputs_enabled = app, 50, False
        L.launch_entry.side_effect = launch

        def resume(pid):
            L.front, L.inputs_enabled = pid, False
            L.frozen.pop(pid, None)
        L.resume_app.side_effect = resume
        L._bring_front.side_effect = lambda: setattr(L, 'inputs_enabled', True)
        prompt = mock.patch.object(main.kiosk, 'password_prompt', return_value=False)
        self.prompt = prompt.start()
        self.addCleanup(prompt.stop)
        popen = mock.patch.object(main.subprocess, 'Popen')
        self.popen = popen.start()
        self.addCleanup(popen.stop)
        quiet = mock.patch('builtins.print')
        quiet.start()
        self.addCleanup(quiet.stop)

    def test_opens_youtube_with_the_code(self):
        self.L.cast_youtube(CODE)
        self.assertIn('pairingCode=abc-1', self.L.launch_entry.call_args.kwargs['extra_command'])
        self.assertEqual(self.L.cast_pid, 50)
        self.assertTrue(self.L._cast_on_screen())

    def test_not_past_the_pin_the_password_or_the_desktop(self):
        for attribute in ('locked', 'desktop_open', 'session_ending'):
            L = mock.Mock(locked=False, desktop_open=False, session_ending=False)
            self.assertTrue(Launcher.can_cast.fget(L))
            setattr(L, attribute, True)
            self.assertFalse(Launcher.can_cast.fget(L))
        self.L.can_cast = False
        self.L.cast_youtube(CODE)
        self.L.can_cast, self.prompt.return_value = True, True
        self.L.cast_youtube(CODE)
        self.L.launch_entry.assert_not_called()

    def test_without_the_youtube_app(self):
        self.L.youtube_app.return_value = None
        self.L.cast_youtube(CODE)
        self.L.launch_entry.assert_not_called()
        self.L.notify.assert_called_once()

    def test_over_another_app(self):
        self.L.running[7], self.L.front, self.L.inputs_enabled = {'name': 'Game', 'path': 'game'}, 7, False
        self.L.cast_youtube(CODE)
        self.L._bring_front.assert_called_once()
        self.L._suspend_apps.assert_called_once()
        self.L.close_app.assert_not_called()
        self.assertEqual(self.L.front, 50)

    def test_already_on_screen_it_gets_the_link(self):
        self.L.running[9], self.L.front, self.L.inputs_enabled = self.app, 9, False
        self.L.cast_youtube(CODE)
        self.L.launch_entry.assert_not_called()
        self.assertIn('pairingCode=abc-1', self.popen.call_args.args[0])
        self.assertEqual(self.L.cast_pid, 9)

    def test_paused_behind_it_comes_back(self):
        self.L.running[9], self.L.frozen[9] = self.app, [9]
        self.L.cast_youtube(CODE)
        self.L.resume_app.assert_called_once_with(9)
        self.popen.assert_called_once()

    def test_paused_behind_another_app_it_is_not_paused_again(self):
        self.L.running.update({7: {'name': 'Game', 'path': 'game'}, 9: self.app})
        self.L.front, self.L.inputs_enabled, self.L.frozen[9] = 7, False, [9]
        self.L.cast_youtube(CODE)
        self.L._suspend_apps.assert_not_called()
        self.L._freeze_apps.assert_called_once()
        self.L.resume_app.assert_called_once_with(9)

    def test_twice_in_a_row_the_last_one_counts(self):
        self.L.cast_youtube({'v': 'first'})
        self.L.cast_youtube({'v': 'second'})
        self.L.cast_youtube({'v': 'third'})
        self.L.launch_entry.assert_called_once()
        self.popen.assert_not_called()
        self.L._cast_since = time.monotonic() - main.CAST_STARTING_S
        Launcher._cast_again(self.L)
        self.popen.assert_called_once()
        self.assertIn('v=third', self.popen.call_args.args[0])

    def test_home_closes_it_and_only_it(self):
        self.L.cast_youtube(CODE)
        self.L.stop_cast_youtube = lambda: Launcher.stop_cast_youtube(self.L)
        Launcher.on_control_command(self.L, 'show')
        self.L.close_app.assert_called_once_with(self.app, silent=True)
        self.L._suspend_apps.assert_not_called()
        self.L.cast_pid = None              # opened by hand: paused, as any other
        Launcher.on_control_command(self.L, 'show')
        self.L.close_app.assert_called_once()
        self.L._suspend_apps.assert_called_once()


class ReceiverTest(unittest.TestCase):
    def test_the_same_device_every_time(self):
        first = identity({})
        self.assertEqual(identity({'cast_uuid': first}), first)
        for bad in ('x', None, 5, '<a>'):
            self.assertNotEqual(identity({'cast_uuid': bad}), bad)

    def test_a_busy_port_is_told(self):
        receiver = Receiver()
        with mock.patch('modules.cast.receiver.server.Server', side_effect=OSError), mock.patch('builtins.print'):
            self.assertFalse(receiver.start('id', 'TV'))
        self.assertEqual((receiver.error, receiver.active), ('port', False))
        with mock.patch('modules.cast.receiver.server.Server') as server, mock.patch('builtins.print'), \
                mock.patch('modules.cast.receiver.ssdp.Announcer', side_effect=OSError):
            self.assertFalse(receiver.start('id', 'TV'))
        server.return_value.stop.assert_called_once()       # nothing is left listening
        self.assertEqual((receiver.error, receiver.active), ('search', False))

    def test_nothing_is_taken_until_told(self):
        self.assertFalse(State().accepting)


if __name__ == '__main__':
    unittest.main()
