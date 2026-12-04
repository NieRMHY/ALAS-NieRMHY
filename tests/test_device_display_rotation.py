"""主显示屏方向读取的离线回归。

覆盖 Connection.read_display_rotation 的严格语义（未知保持 None、不回落成 0）
与 get_orientation 的宽松兼容路径；全部使用 dumpsys 文本样本，不连接设备。
"""
import unittest
from unittest.mock import Mock, patch

from module.base.runtime_params import RETRY_TRIES
from module.device.connection import Connection
from module.device.device import Device
from module.device.method.azurpilot_android import AzurPilotAndroid
from module.exception import EmulatorNotRunningError


def viewport(orientation, display_id=0, valid='true'):
    identifier = '' if display_id is None else f'displayId={display_id}, '
    return (
        f'  DisplayViewport{{type=INTERNAL, {identifier}uniqueId=local:0, '
        f'valid={valid}, isActive=true, orientation={orientation}, '
        'logicalFrame=[0,0,1280,720], physicalFrame=[0,0,1280,720], '
        'deviceWidth=1280, deviceHeight=720}\n'
    )


def dumpsys(*viewports):
    return 'DISPLAY MANAGER (dumpsys display)\n' + ''.join(viewports)


def connection(output):
    device = object.__new__(Connection)
    device.orientation = 0
    device.adb_shell = Mock(return_value=output)
    return device


class DisplayRotationParsingTest(unittest.TestCase):
    def test_reads_primary_display_rotation(self):
        for expected in range(4):
            with self.subTest(rotation=expected):
                device = connection(dumpsys(viewport(expected)))
                self.assertEqual(expected, device.read_display_rotation())
                device.adb_shell.assert_called_once_with(['dumpsys', 'display'], timeout=10)

    def test_timeout_is_passed_through_once(self):
        device = connection(dumpsys(viewport(1)))
        self.assertEqual(1, device.read_display_rotation(timeout=2))
        device.adb_shell.assert_called_once_with(['dumpsys', 'display'], timeout=2)

    def test_secondary_display_is_ignored(self):
        device = connection(dumpsys(viewport(3, display_id=2), viewport(1)))
        self.assertEqual(1, device.read_display_rotation())

    def test_conflicting_or_inactive_viewports_do_not_identify_a_rotation(self):
        self.assertIsNone(connection(dumpsys(viewport(0), viewport(2))).read_display_rotation())
        asleep = viewport(0).replace('isActive=true', 'isActive=false')
        self.assertIsNone(connection(asleep).read_display_rotation())
        self.assertEqual(2, connection(dumpsys(asleep, viewport(2))).read_display_rotation())

    def test_only_secondary_display_is_unknown(self):
        device = connection(dumpsys(viewport(3, display_id=2)))
        self.assertIsNone(device.read_display_rotation())

    def test_invalid_orientation_is_unknown(self):
        for value in (4, 7, 90):
            with self.subTest(orientation=value):
                device = connection(dumpsys(viewport(value)))
                self.assertIsNone(device.read_display_rotation())

    def test_missing_orientation_is_unknown(self):
        output = (
            '  DisplayViewport{type=INTERNAL, displayId=0, valid=true, isActive=true, '
            'deviceWidth=1280, deviceHeight=720}\n')
        self.assertIsNone(connection(output).read_display_rotation())

    def test_invalid_viewport_is_skipped(self):
        device = connection(dumpsys(viewport(1, valid='false'), viewport(2)))
        self.assertEqual(2, device.read_display_rotation())
        only_invalid = connection(dumpsys(viewport(1, valid='false')))
        self.assertIsNone(only_invalid.read_display_rotation())

    def test_field_order_does_not_matter(self):
        output = (
            '  DisplayViewport{orientation=3, valid=true, displayId=0, '
            'deviceWidth=1280, deviceHeight=720}\n')
        self.assertEqual(3, connection(output).read_display_rotation())

    def test_legacy_single_viewport_without_display_id(self):
        device = connection(dumpsys(viewport(2, display_id=None)))
        self.assertEqual(2, device.read_display_rotation())

    def test_multiple_viewports_without_display_id_are_unknown(self):
        anonymous = viewport(1, display_id=None)
        for output in (dumpsys(anonymous, anonymous), dumpsys(viewport(0, display_id=2), anonymous),
                       anonymous.replace('type=INTERNAL', 'type=EXTERNAL')):
            with self.subTest(output=output):
                self.assertIsNone(connection(output).read_display_rotation())

    def test_dumpsys_without_viewport_is_unknown(self):
        output = 'Display Devices:\n  DisplayDeviceInfo{mDisplayId=0, 1280 x 720, rotation=1}\n'
        self.assertIsNone(connection(output).read_display_rotation())
        self.assertIsNone(connection('').read_display_rotation())


class DisplayRotationReadOnlyTest(unittest.TestCase):
    def test_does_not_cache_orientation(self):
        device = connection(dumpsys(viewport(1)))
        device.orientation = 3
        device.read_display_rotation()
        self.assertEqual(3, device.orientation)

    def test_single_shot_without_retry(self):
        device = connection(None)
        device.adb_shell = Mock(side_effect=RuntimeError('adb 断开'))
        with self.assertRaises(RuntimeError):
            device.read_display_rotation(timeout=2)
        self.assertEqual(1, device.adb_shell.call_count)


class GetOrientationCompatTest(unittest.TestCase):
    def test_primary_rotation_is_cached(self):
        device = connection(dumpsys(viewport(2)))
        self.assertEqual(2, device.get_orientation())
        self.assertEqual(2, device.orientation)
        device.adb_shell.assert_called_once_with(['dumpsys', 'display'], timeout=10)

    def test_unparsable_display_falls_back_to_zero(self):
        device = connection('Display Devices: 没有 DisplayViewport\n')
        self.assertEqual(0, device.get_orientation())
        self.assertEqual(0, device.orientation)

    def test_secondary_only_falls_back_to_zero(self):
        device = connection(dumpsys(viewport(3, display_id=2)))
        self.assertEqual(0, device.get_orientation())

    def test_retry_wraps_the_shell_call_once(self):
        device = connection(None)
        device.adb_shell = Mock(side_effect=RuntimeError('adb 断开'))
        with patch('module.device.connection.time.sleep'):
            with self.assertRaises(EmulatorNotRunningError):
                device.get_orientation()
        self.assertEqual(RETRY_TRIES, device.adb_shell.call_count)


class BridgeRotationTest(unittest.TestCase):
    class Bridge(AzurPilotAndroid, Connection):
        pass

    def bridge(self, serial, output=''):
        device = object.__new__(self.Bridge)
        device.serial = serial
        device.adb_shell = Mock(return_value=output)
        return device

    def test_bridge_returns_zero_without_adb(self):
        device = self.bridge('azurpilot_android', dumpsys(viewport(2)))
        self.assertEqual(0, device.read_display_rotation(timeout=2))
        device.adb_shell.assert_not_called()

    def test_non_bridge_serial_uses_dumpsys(self):
        device = self.bridge('127.0.0.1:7555', dumpsys(viewport(3)))
        self.assertEqual(3, device.read_display_rotation(timeout=2))
        device.adb_shell.assert_called_once_with(['dumpsys', 'display'], timeout=2)


class DeviceRotationContractTest(unittest.TestCase):
    def device(self, output):
        device = object.__new__(Device)
        device.serial = '127.0.0.1:7555'
        device.orientation = 0
        device.adb_shell = Mock(return_value=output)
        device.on_orientation_change_maatouch = Mock()
        return device

    def test_read_does_not_trigger_maatouch_callback(self):
        device = self.device(dumpsys(viewport(1)))
        device.read_display_rotation(timeout=2)
        device.on_orientation_change_maatouch.assert_not_called()

    def test_get_orientation_still_triggers_callback(self):
        device = self.device(dumpsys(viewport(1)))
        self.assertEqual(1, device.get_orientation())
        device.on_orientation_change_maatouch.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
