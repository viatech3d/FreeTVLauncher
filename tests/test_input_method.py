import os
import unittest
from unittest import mock

from modules.atv.theme import Scale
from modules.keyboard import __main__ as im
from modules.keyboard import wire
from modules.keyboard.board import Board

UP, DOWN, LEFT, RIGHT, ENTER, ESC, BACKSPACE, KEY_A = 103, 108, 105, 106, 28, 1, 14, 30
CONTEXT, GRAB = 20, 21


class Conn:
    def __init__(self):
        self.sent = []
        self.handlers = {}
        self.fds = []

    def new_id(self, handler=None):
        self.handlers[GRAB] = handler
        return GRAB

    def send(self, obj, opcode, payload=b'', fds=()):
        self.sent.append((obj, opcode, payload))


class Timer:
    running = False

    def start(self, ms=0):
        self.running = True

    def stop(self):
        self.running = False

    def setInterval(self, ms):
        pass


class Method(im.InputMethod):
    """The input method without a compositor or drawing."""

    def __init__(self):
        self.conn, self.board = Conn(), Board('en')
        self.context = self.grab = None
        self.serial, self.visible, self.held, self.repeating = 0, False, {}, None
        self.can_show = True
        self.surface, self.buffer, self.blank, self.timer = 5, 6, 7, Timer()
        self.menu, self.menu_timer = None, Timer()

    def draw(self):
        pass

    revealed = 0

    def reveal(self):
        self.revealed += 1

    def activate(self):
        self._on_method(0, wire.Reader(wire.u(CONTEXT)))
        self.open()
        self.conn.sent.clear()

    def key(self, code, state):
        data = wire.u(7) + wire.u(0) + wire.u(code) + wire.u(state)
        self._on_keyboard(3, wire.Reader(data))

    def tap(self, code):
        self.key(code, 1)
        self.key(code, 0)

    def requests(self, opcode):
        return [wire.Reader(p) for o, op, p in self.conn.sent if o == CONTEXT and op == opcode]

    def committed(self):
        out = []
        for r in self.requests(1):
            r.u()
            out.append(r.s())
        return out

    def keysyms(self):
        out = []
        for r in self.requests(8):
            r.u(), r.u()
            out.append((r.u(), r.u()))
        return out


class InputMethodTest(unittest.TestCase):
    def setUp(self):
        self.m = Method()
        self.m.activate()

    def test_a_text_field_alone_shows_nothing_and_passes_the_keys_on(self):
        m = Method()
        m._on_method(0, wire.Reader(wire.u(CONTEXT)))
        self.assertFalse(m.visible)
        m.conn.sent.clear()
        for code in (ENTER, DOWN, ESC, KEY_A):
            m.tap(code)
        self.assertEqual(len(m.requests(10)), 8)
        self.assertEqual(m.committed(), [])

    def test_asking_shows_it_with_a_single_grab(self):
        m = Method()
        m._on_method(0, wire.Reader(wire.u(CONTEXT)))
        m.open()
        m.tap(ESC)
        m.open()
        self.assertTrue(m.visible)
        self.assertEqual(m.revealed, 2)
        self.assertEqual(m.conn.sent.count((CONTEXT, 9, wire.u(GRAB))), 1)

    def test_menu_held_opens_it_and_the_application_does_not_see_it(self):
        self.m.tap(ESC)
        self.m.key(127, 1)
        self.m._menu_held()
        self.m.key(127, 0)
        self.assertTrue(self.m.visible)
        self.assertEqual(self.m.requests(10), [])

    def test_short_menu_goes_to_the_application(self):
        self.m.tap(ESC)
        self.m.key(139, 1)
        self.assertEqual(self.m.requests(10), [])
        self.m.key(139, 0)
        sent = [(r.u(), r.u(), r.u(), r.u())[2:] for r in self.m.requests(10)]
        self.assertEqual(sent, [(139, 1), (139, 0)])
        self.assertFalse(self.m.menu_timer.running)

    def test_types_with_the_arrows_and_ok(self):
        self.m.tap(ENTER)
        self.m.tap(RIGHT)
        self.m.tap(ENTER)
        self.assertEqual(self.m.committed(), ['q', 'w'])
        self.assertEqual(self.m.requests(10), [], 'nothing reaches the application')

    def test_uses_the_serial_of_the_field(self):
        self.m._on_context(4, wire.Reader(wire.u(42)))
        self.m.tap(ENTER)
        self.assertEqual(self.m.requests(1)[0].u(), 42)

    def test_backspace(self):
        self.m.tap(BACKSPACE)
        self.assertEqual(self.m.keysyms(), [(0xff08, 1), (0xff08, 0)])

    def test_back_hides(self):
        self.m.tap(ESC)
        self.assertFalse(self.m.visible)
        self.assertEqual(self.m.requests(10), [])

    def test_hidden_passes_the_keys_on(self):
        self.m.tap(ESC)
        self.m.tap(DOWN)
        self.assertEqual(len(self.m.requests(10)), 2)

    def test_a_real_keyboard_hides_it(self):
        self.m.tap(KEY_A)
        self.assertFalse(self.m.visible)
        self.assertEqual(len(self.m.requests(10)), 2)

    def test_remote_buttons_do_not_hide_it(self):
        for code in (115, 163):
            self.m.tap(code)
        self.assertTrue(self.m.visible)

    def test_is_not_opened_if_the_panel_cannot_be_seen(self):
        m = Method()
        m.can_show = False
        m._on_method(0, wire.Reader(wire.u(CONTEXT)))
        m.open()
        self.assertFalse(m.visible)
        self.assertNotIn(CONTEXT, [obj for obj, _, _ in m.conn.sent], 'no keys are grabbed')

    def test_release_of_a_key_pressed_before_goes_to_the_application(self):
        self.m.key(ENTER, 0)
        self.assertEqual(len(self.m.requests(10)), 1)

    def test_held_arrow_repeats_until_released(self):
        self.m.key(RIGHT, 1)
        self.assertTrue(self.m.timer.running)
        self.m._repeat()
        self.assertEqual(self.m.board.col, 2)
        self.m.key(RIGHT, 0)
        self.assertFalse(self.m.timer.running)

    def test_leaving_the_field_hides_it(self):
        self.m._on_method(1, wire.Reader(wire.u(CONTEXT)))
        self.assertFalse(self.m.visible)
        self.assertIsNone(self.m.context)

    def test_shows_the_text_around_the_cursor(self):
        self.m._on_context(0, wire.Reader(wire.s('añob') + wire.u(3) + wire.u(3)))
        self.assertEqual(self.m.board.preview, ('añ', 'ob'))


class StartTest(unittest.TestCase):
    def test_a_field_already_focused_at_start(self):
        class Compositor(Conn):
            globals = dict.fromkeys(('wl_compositor', 'wl_shm', 'wl_output',
                                     'zwp_input_panel_v1', 'zwp_input_method_v1'))
            pending = None

            def bind(self, name, version, handler=None):
                if name == 'zwp_input_method_v1':
                    self.pending = handler
                return 3

            def roundtrip(self):
                if self.pending:
                    self.pending(0, wire.Reader(wire.u(CONTEXT)))

        class Started(im.InputMethod):
            def _make_buffer(self, width, height):
                self.buffer, self.blank = 6, 7

            def draw(self):
                pass

        conn = Compositor()
        qt = mock.Mock(QTimer=lambda: mock.Mock())
        with mock.patch.dict(os.environ, {'KWIN_IM_SHOW_ALWAYS': '1'}):
            method = Started(conn, Board('en'), Scale, qt)
        conn.roundtrip()
        self.assertIsNotNone(method.context)


class WireTest(unittest.TestCase):
    def test_string_round_trip(self):
        for text in ('', 'abc', 'abcd', 'ñandú'):
            data = wire.s(text) + wire.u(9)
            self.assertEqual(len(data) % 4, 0)
            r = wire.Reader(data)
            self.assertEqual((r.s(), r.u()), (text, 9))

    def test_signed(self):
        self.assertEqual(wire.Reader(wire.i(-3)).i(), -3)
