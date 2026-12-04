"""验证工具超时仍保留执行槽、关闭排空及设备子进程回收。"""
import asyncio
import json
import multiprocessing
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, call, patch

from module.api.protocol import ApiError
from module.mcp.device_worker import restart_adb
from module.mcp.execution import BoundedCalls, DEVICE_TIMEOUTS, DeviceCleanupError, run_device


def fake_device_result(operation, instance, params, result_path):
    Path(result_path).write_text(
        json.dumps({'text': f'{operation}:{instance}', 'params': params}), encoding='utf-8')


def fake_device_hang(operation, instance, params, result_path):
    time.sleep(60)


class BoundedCallsTest(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_close_does_not_cancel_thread_future(self):
        runner = BoundedCalls(limit=1)
        entered, release = threading.Event(), threading.Event()

        def work():
            entered.set()
            release.wait(5)
            return '完成'

        task = asyncio.create_task(runner.run(work))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            future = next(iter(runner.pending))
            closing = asyncio.create_task(runner.close())
            await asyncio.sleep(0)
            closing.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await closing
            self.assertFalse(future.cancelled())
        finally:
            release.set()
            await runner.close()
        self.assertEqual('完成', await task)
        self.assertEqual('完成', future.result())

    async def test_timeout_keeps_capacity_and_close_drains_work(self):
        runner = BoundedCalls(limit=1)
        release = threading.Event()
        try:
            with self.assertRaisesRegex(ApiError, '超时'):
                await runner.run(release.wait, 5, timeout=0.01)
            with self.assertRaisesRegex(ApiError, '执行槽已满'):
                await runner.run(lambda: None)
            closing = asyncio.create_task(runner.close())
            await asyncio.sleep(0)
            self.assertFalse(closing.done())
            with self.assertRaisesRegex(ApiError, '正在关闭'):
                await runner.run(lambda: None)
        finally:
            release.set()
            await runner.close()
        await closing

    async def test_cancellation_does_not_free_capacity(self):
        runner = BoundedCalls(limit=1)
        entered, release = threading.Event(), threading.Event()

        def work():
            entered.set()
            release.wait(5)

        task = asyncio.create_task(runner.run(work))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            with self.assertRaisesRegex(ApiError, '执行槽已满'):
                await runner.run(lambda: None)
        finally:
            release.set()
            await runner.close()


class DeviceCaptureTest(unittest.TestCase):
    def test_capture_skips_game_side_effects_of_device_screenshot(self):
        """观测与动作前校验必须是只读：不能触发夜间委托点击与统计写盘。"""
        import numpy as np

        from module.device.screenshot import Screenshot
        from module.mcp import device_contract, device_worker

        class FakeDevice:
            config = SimpleNamespace(Emulator_ScreenshotMethod='ADB')
            read_display_rotation = Mock(return_value=1)

            def screenshot(self):
                raise AssertionError('MCP 观测不应走 Device.screenshot')

        device = FakeDevice()
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(device_contract, 'frame_root',
                             lambda: Path(directory) / 'mcp_frames'), \
                patch.object(Screenshot, 'screenshot',
                             return_value=np.zeros((720, 1280, 3), dtype='uint8')) as raw:
            result = device_worker.capture(device, 'demo')
            record = device_contract.load_frame('demo', result['frame_id'])
        raw.assert_called_once_with(device)
        self.assertEqual([call(timeout=2), call(timeout=2)], device.read_display_rotation.call_args_list)
        self.assertEqual((1280, 720), (result['width'], result['height']))
        self.assertEqual('landscape', result['orientation'])
        self.assertEqual(1, result['rotation'])
        self.assertEqual(1, record['rotation'])

    # Add by MHY, 截图后端失败时也保持观测只读，不能借回退触发游戏点击。
    def test_capture_failure_does_not_fall_back_to_game_screenshot(self):
        from module.device.screenshot import Screenshot
        from module.exception import RequestHumanTakeover
        from module.mcp.device_worker import capture_image

        device = SimpleNamespace(screenshot=Mock())
        with patch.object(Screenshot, 'screenshot', side_effect=RequestHumanTakeover('截图后端不可用')):
            with self.assertRaises(RequestHumanTakeover):
                capture_image(device)
        device.screenshot.assert_not_called()


class DeviceObservationRotationTest(unittest.TestCase):
    """横屏后端在设备旋转后仍返回 1280x720，必须用设备旋转值判定观测失效。"""

    @staticmethod
    def frame(rotation=1, width=1280, height=720, orientation='landscape'):
        return {'width': width, 'height': height, 'orientation': orientation, 'rotation': rotation}

    def test_matching_rotation_and_shape_passes(self):
        from module.mcp.device_worker import verify_observation

        for rotation in range(4):
            with self.subTest(rotation=rotation):
                verify_observation(self.frame(rotation), self.frame(rotation))

    def test_rotation_change_is_rejected_even_when_image_shape_is_unchanged(self):
        from module.mcp.device_worker import DeviceOperationError, verify_observation

        with self.assertRaises(DeviceOperationError) as caught:
            verify_observation(self.frame(1), self.frame(2))
        self.assertEqual('STALE_OBSERVATION', caught.exception.code)
        self.assertEqual({'observed_rotation': 1, 'current_rotation': 2},
                         caught.exception.details)

    def test_frame_without_rotation_must_be_reobserved(self):
        from module.mcp.device_worker import DeviceOperationError, verify_observation

        legacy = self.frame()
        del legacy['rotation']
        for observed, current in ((legacy, self.frame()), (self.frame(None), self.frame()),
                                  (self.frame(), self.frame(None)), (self.frame(None), self.frame(None)),
                                  (self.frame(False), self.frame(0)), (self.frame(1), self.frame(True))):
            with self.subTest(observed=observed, current=current):
                with self.assertRaises(DeviceOperationError) as caught:
                    verify_observation(observed, current)
                self.assertEqual('STALE_OBSERVATION', caught.exception.code)

    def test_size_change_is_still_rejected(self):
        from module.mcp.device_worker import DeviceOperationError, verify_observation

        with self.assertRaises(DeviceOperationError) as caught:
            verify_observation(self.frame(1), self.frame(1, width=720, height=1280,
                                                       orientation='portrait'))
        self.assertEqual('STALE_OBSERVATION', caught.exception.code)

    def test_capture_marks_rotation_unknown_when_orientation_read_fails(self):
        """方向读取失败仍返回已采集的画面，但不能作为坐标参照。"""
        import numpy as np

        from module.device.screenshot import Screenshot
        from module.exception import EmulatorNotRunningError
        from module.mcp import device_contract, device_worker

        device = SimpleNamespace(
            config=SimpleNamespace(Emulator_ScreenshotMethod='nemu_ipc'),
            read_display_rotation=Mock(side_effect=EmulatorNotRunningError('离线')),
        )
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(device_contract, 'frame_root',
                             lambda: Path(directory) / 'mcp_frames'), \
                patch.object(device_worker, 'logger'), \
                patch.object(Screenshot, 'screenshot',
                             return_value=np.zeros((720, 1280, 3), dtype='uint8')):
            result = device_worker.capture(device, 'demo')
            record = device_contract.load_frame('demo', result['frame_id'])
        self.assertIsNone(result['rotation'])
        self.assertIsNone(record['rotation'])
        self.assertTrue(result['image'])
        with self.assertRaises(device_worker.DeviceOperationError):
            device_worker.verify_observation(record, {**record, 'rotation': 1})

    def test_rotation_change_during_capture_marks_only_that_frame_unknown(self):
        import numpy as np

        from module.device.screenshot import Screenshot
        from module.mcp import device_contract, device_worker

        events = []
        rotations = iter([1, 2, 2, 2])
        device = SimpleNamespace(
            config=SimpleNamespace(Emulator_ScreenshotMethod='nemu_ipc'),
            read_display_rotation=lambda **_: events.append('rotation') or next(rotations),
        )
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(device_contract, 'frame_root',
                             lambda: Path(directory) / 'mcp_frames'), \
                patch.object(Screenshot, 'screenshot',
                             side_effect=lambda target: events.append('screenshot')
                             or np.zeros((720, 1280, 3), dtype='uint8')):
            first = device_worker.capture(device, 'demo')
            stable = device_worker.capture(device, 'demo')
            self.assertIsNone(device_contract.load_frame('demo', first['frame_id'])['rotation'])
        self.assertIsNone(first['rotation'])
        self.assertEqual(2, stable['rotation'])
        self.assertEqual(['rotation', 'screenshot', 'rotation'] * 2, events)


class DeviceRotationDispatchTest(unittest.TestCase):
    def setUp(self):
        from module.mcp import device_worker

        self.perform = device_worker.perform
        self.enterContext(patch.dict('os.environ'))
        self.enterContext(patch.object(device_worker, 'prepare_environment'))
        self.enterContext(patch('module.config.config.AzurLaneConfig'))
        self.device = self.enterContext(patch('module.device.device.Device')).return_value
        self.device.config.Emulator_ControlMethod = 'MaaTouch'
        self.capture = self.enterContext(patch.object(device_worker, 'capture'))
        self.frame = {'width': 1280, 'height': 720, 'orientation': 'landscape', 'rotation': 0,
                      'frame_id': 'b' * 32, 'signature': [0, 1]}
        self.capture.return_value = self.frame
        self.load = self.enterContext(patch('module.mcp.device_contract.load_frame', return_value=self.frame))
        self.dispatch = self.enterContext(patch.object(device_worker, 'dispatch_control', return_value={}))

    def test_unknown_rotation_stops_coordinates_before_dispatch_with_or_without_reference(self):
        from module.mcp.device_contract import DeviceOperationError

        self.capture.return_value = {**self.frame, 'rotation': None}
        for operation in ('click', 'swipe', 'long_press'):
            for ref in ({}, {'frame_id': 'a' * 32}):
                with self.subTest(operation=operation, ref=ref):
                    with self.assertRaises(DeviceOperationError) as caught:
                        self.perform(operation, 'demo', {'verify': False, **ref})
                    self.assertEqual('STALE_OBSERVATION', caught.exception.code)
        self.dispatch.assert_not_called()
        self.device.on_orientation_change_maatouch.assert_not_called()

    def test_stable_new_rotation_never_dispatches_old_coordinates(self):
        from module.mcp.device_contract import DeviceOperationError

        self.capture.return_value = {**self.frame, 'rotation': 2}
        with self.assertRaises(DeviceOperationError) as caught:
            self.perform('click', 'demo', {'frame_id': 'a' * 32, 'verify': False})
        self.assertEqual({'observed_rotation': 0, 'current_rotation': 2}, caught.exception.details)
        self.dispatch.assert_not_called()

    def test_minitouch_handshake_cannot_overwrite_the_verified_input_rotation(self):
        from module.mcp.device_contract import DeviceOperationError

        self.device.config.Emulator_ControlMethod = 'minitouch'
        self.capture.return_value = {**self.frame, 'rotation': 3}
        self.device.read_display_rotation.side_effect = [3, 1, None]
        handshake = PropertyMock(side_effect=lambda: setattr(self.device, 'orientation', 0))
        with patch.object(type(self.device), 'minitouch_builder', handshake, create=True):
            self.perform('click', 'demo', {'verify': False})
            self.assertEqual(3, self.device.orientation)
            for changed in (1, None):
                with self.subTest(rotation=changed), self.assertRaises(DeviceOperationError):
                    self.perform('click', 'demo', {'verify': False})
        self.assertEqual(3, handshake.call_count)
        self.dispatch.assert_called_once()

    def test_key_and_text_check_referenced_shape_without_requiring_rotation(self):
        from module.mcp.device_contract import DeviceOperationError

        self.capture.return_value = {**self.frame, 'rotation': None}
        for operation in ('press_key', 'input_text'):
            for ref in ({}, {'frame_id': 'a' * 32}):
                with self.subTest(operation=operation, ref=ref):
                    result = self.perform(operation, 'demo', {'verify': False, **ref})
                    self.assertEqual(bool(ref), result['observation_verified'])
        self.assertEqual(4, self.dispatch.call_count)
        self.device.on_orientation_change_maatouch.assert_not_called()
        self.load.return_value = {**self.frame, 'width': 720}
        with self.assertRaises(DeviceOperationError):
            self.perform('press_key', 'demo', {'verify': False, 'frame_id': 'a' * 32})
        self.assertEqual(4, self.dispatch.call_count)

    def test_legacy_click_preserves_dispatch_when_only_the_followup_rotation_is_unknown(self):
        self.capture.side_effect = [self.frame, {**self.frame, 'frame_id': 'c' * 32, 'rotation': None}]
        with patch('module.mcp.device_worker.time.sleep'):
            result = self.perform('click', 'demo', {})
        self.dispatch.assert_called_once()
        self.assertEqual(0, self.device.orientation)
        self.device.on_orientation_change_maatouch.assert_called_once_with()
        self.assertEqual('c' * 32, result['frame_id'])
        self.assertFalse(result['observation_verified'])
        self.assertFalse(result['frame_changed'])


class DeviceExecutionTest(unittest.TestCase):
    def test_real_spawn_returns_result_without_loading_device(self):
        with patch('module.mcp.device_worker.execute', fake_device_result):
            self.assertEqual({'text': 'get_screenshot:demo', 'params': {}},
                             run_device('get_screenshot', 'demo'))

    def test_control_parameters_are_forwarded_to_worker(self):
        params = {'x': 320, 'y': 180, 'lease_id': 'a' * 32}
        with patch('module.mcp.device_worker.execute', fake_device_result):
            self.assertEqual({'text': 'click:demo', 'params': params},
                             run_device('click', 'demo', params))

    def test_real_spawn_timeout_reaps_child(self):
        started = time.monotonic()
        with patch('module.mcp.device_worker.execute', fake_device_hang), \
                patch.dict(DEVICE_TIMEOUTS, {'get_screenshot': 0.2}):
            with self.assertRaisesRegex(ApiError, '设备操作超时'):
                run_device('get_screenshot', 'demo')
        self.assertLess(time.monotonic() - started, 10)
        self.assertFalse(any(process.name == 'mcp-device' for process in multiprocessing.active_children()))

    def test_device_timeout_stops_tree_and_closes_handle(self):
        process = Mock()
        process.is_alive.side_effect = [True, True]
        context = Mock()
        context.Process.return_value = process
        with patch('module.mcp.execution.multiprocessing.get_context', return_value=context), \
                patch('module.runtime.process_control.stop_process_tree', return_value=True) as stop:
            with self.assertRaisesRegex(ApiError, '设备操作超时'):
                run_device('get_screenshot', 'demo')
        process.join.assert_called_once_with(45)
        stop.assert_called_once_with(process, name='MCP 设备操作', timeout=2, kill_timeout=3)
        process.close.assert_called_once_with()

    def test_failed_tree_cleanup_preserves_root_handle(self):
        process = Mock()
        process.is_alive.return_value = True
        context = Mock()
        context.Process.return_value = process
        with patch('module.mcp.execution.multiprocessing.get_context', return_value=context), \
                patch('module.runtime.process_control.stop_process_tree', return_value=False):
            with self.assertRaises(DeviceCleanupError) as error:
                run_device('get_screenshot', 'demo')
        self.assertIs(process, error.exception.process)
        process.kill.assert_not_called()
        process.close.assert_not_called()

    def test_adb_commands_have_timeout_and_failures_propagate(self):
        with patch('module.mcp.device_worker.adb_executable', return_value='adb'), \
                patch('module.mcp.device_worker.adb_serials', return_value=['127.0.0.1:16384']), \
                patch('module.mcp.device_worker.subprocess.run') as run:
            run.return_value = Mock(returncode=0, stdout='connected\nList of devices attached\n'
                                                           '127.0.0.1:16384\tdevice\n')
            restarted = restart_adb()
            self.assertEqual([['adb', 'kill-server'], ['adb', 'start-server'],
                              ['adb', 'connect', '127.0.0.1:16384'], ['adb', 'devices']],
                             [call.args[0] for call in run.call_args_list])
            for call in run.call_args_list:
                self.assertEqual(20, call.kwargs['timeout'])
            self.assertEqual(['127.0.0.1:16384'], restarted['reconnected'])
            self.assertEqual(['127.0.0.1:16384'], restarted['devices'])
            run.reset_mock()
            run.side_effect = TimeoutError('模拟超时')
            with self.assertRaises(TimeoutError):
                restart_adb()
            self.assertEqual(1, run.call_count)


if __name__ == '__main__':
    unittest.main()
