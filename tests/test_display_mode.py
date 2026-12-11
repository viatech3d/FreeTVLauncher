import unittest

from modules.atv.system_settings import mode_args

HD, UHD, UHD30 = (1920, 1080, 60.0), (3840, 2160, 60.0), (3840, 2160, 30.0)


def state(**kw):
    return dict({'name': 'HDMI-A-1', 'modes': {HD: '1', UHD: '2', UHD30: '5'},
                 'mode_id': '1', 'scale': 1, 'max_bpc': 0}, **kw)


class ModeArgsTest(unittest.TestCase):
    def test_4k60_uses_8_bits_and_keeps_the_size(self):
        apply, revert = mode_args(state(), UHD, rescale=True)
        self.assertEqual(apply, ['output.HDMI-A-1.mode.2', 'output.HDMI-A-1.maxbpc.8',
                                 'output.HDMI-A-1.scale.2'])
        self.assertEqual(revert, ['output.HDMI-A-1.mode.1', 'output.HDMI-A-1.maxbpc.automatic',
                                  'output.HDMI-A-1.scale.1'])

    def test_back_to_1080p(self):
        apply, revert = mode_args(state(mode_id='2', scale=2, max_bpc=8), HD, rescale=True)
        self.assertIn('output.HDMI-A-1.maxbpc.automatic', apply)
        self.assertIn('output.HDMI-A-1.scale.1', apply)
        self.assertIn('output.HDMI-A-1.maxbpc.8', revert)
        self.assertIn('output.HDMI-A-1.scale.2', revert)

    def test_4k30_keeps_full_color(self):
        self.assertIn('output.HDMI-A-1.maxbpc.automatic', mode_args(state(), UHD30)[0])

    def test_refresh_rate_does_not_touch_the_scale(self):
        self.assertFalse([a for a in mode_args(state(), UHD)[0] if '.scale.' in a])

    def test_without_color_depth_setting(self):
        self.assertEqual(mode_args(state(max_bpc=None), UHD)[0], ['output.HDMI-A-1.mode.2'])
