"""仓库与船坞连续扫描的滑动回退，按后端实际能力选择持续按住或整段滑动。"""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

from module.device.scroll_capture import SWIPE_METHODS, scroll_capture_device
from module.exception import ScriptError


def fake_device(method):
    device = MagicMock()
    device.config = SimpleNamespace(Emulator_ControlMethod=method)
    device.screenshot_backend = 'ADB'
    return device


class ScrollCaptureFallbackTests(unittest.TestCase):
    def test_backend_without_live_drag_falls_back_to_whole_swipes(self):
        device = fake_device('ADB')
        stop = threading.Event()
        stops = []

        def swipe(*args, **kwargs):
            stops.append(1)
            stop.set()

        device.swipe.side_effect = swipe
        with scroll_capture_device(device, '仓库') as (_, scroll):
            scroll((1160, 600), speed=1000., stop=stop)
        self.assertTrue(stops)
        device.swipe.assert_called()
        device.live_drag.assert_not_called()

    def test_azurpilot_android_keeps_whole_swipes(self):
        device = fake_device('azurpilot_android')
        stop = threading.Event()
        device.swipe.side_effect = lambda *args, **kwargs: stop.set()
        with scroll_capture_device(device, '船坞') as (_, scroll):
            scroll((1160, 600), speed=1000., stop=stop)
        device.swipe.assert_called_once()
        device.live_drag.assert_not_called()

    def test_backend_without_any_drag_support_reports_method(self):
        device = fake_device('Hermit')
        stop = threading.Event()
        with scroll_capture_device(device, '船坞') as (_, scroll):
            with self.assertRaisesRegex(ScriptError, 'Hermit'):
                scroll((1160, 600), speed=1000., stop=stop)
        device.swipe.assert_not_called()
        device.live_drag.assert_not_called()

    def test_live_drag_backends_keep_continuous_touch(self):
        for method in ('minitouch', 'MaaTouch', 'uiautomator2', 'scrcpy', 'nemu_ipc'):
            with self.subTest(method=method):
                device = fake_device(method)
                stop = threading.Event()
                stop.set()
                with scroll_capture_device(device, '仓库') as (_, scroll):
                    scroll((1160, 600), speed=1000., stop=stop)
                device.live_drag.assert_called_once()
                device.swipe.assert_not_called()

    def test_swipe_capability_covers_every_live_drag_backend(self):
        # 持续按住与整段滑动共用一份能力表，避免新增后端时静默丢失滑动回退。
        self.assertIn('ADB', SWIPE_METHODS)
        for method in ('minitouch', 'MaaTouch', 'uiautomator2', 'scrcpy', 'nemu_ipc', 'azurpilot_android'):
            self.assertIn(method, SWIPE_METHODS)


if __name__ == '__main__':
    unittest.main()
