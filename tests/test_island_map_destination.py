"""岛屿地图目的地导航（离线）：港口有备选图标，主图标点不中时要继续尝试备选。

Modify by MHY, 2026-12-02：港口的珍珠 NPC 会让地图图标换色，ISLAND_MAP_PORT 只认原色，
上岛时会一直点不中；ISLAND_MAP_PORT_ALT 是同一位置的备选模板。
"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from module.island.assets import (
    ISLAND_MAP_CONFIRM,
    ISLAND_MAP_FARM,
    ISLAND_MAP_FARM_CHECK,
    ISLAND_MAP_PORT,
    ISLAND_MAP_PORT_ALT,
    ISLAND_MAP_PORT_CHECK,
)
from module.island.island import Island
from module.ui.assets import ISLAND_CHECK


class AlwaysReached:
    """确认等待计时器：测试里不需要真的等。"""

    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        return self

    def reached(self):
        return True

    def reset(self):
        pass


class FakeLoop:
    def __call__(self, timeout=None, skip_first=True):
        return iter(range(10))


def island():
    obj = object.__new__(Island)
    obj.device = SimpleNamespace(click=Mock(), sleep=Mock())
    obj.config = SimpleNamespace()
    obj.loop = FakeLoop()
    obj.goto_island_map = Mock(return_value=True)
    obj.ui_additional = Mock(return_value=False)
    obj.ui_page_appear = Mock(return_value=False)
    obj.is_in_friend_island = Mock(return_value=False)
    return obj


def destination_hit(button, check_button, hit):
    """点击指定目的地按钮后记录命中，右侧详情页与岛屿主页随后识别为已到达。"""
    def appear_then_click(target, **kwargs):
        if target is button:
            hit.add(button)
            return True
        return False

    def appear(target, **kwargs):
        if target is check_button:
            return button in hit
        return target is ISLAND_CHECK

    return appear_then_click, appear


class IslandMapDestinationTest(unittest.TestCase):
    def run_goto(self, obj, destination):
        with patch('module.island.island.read_run_param', return_value=0), \
                patch('module.island.island.Timer', AlwaysReached):
            return obj.island_map_goto(destination)

    def test_port_falls_back_to_alternate_icon(self):
        obj = island()
        hit = set()
        primary = Mock(return_value=False)
        clicked = []

        def appear_then_click(target, **kwargs):
            if target is ISLAND_MAP_PORT:
                clicked.append(target)
                return primary()
            if target is ISLAND_MAP_PORT_ALT:
                clicked.append(target)
                hit.add('port')
                return True
            return False

        obj.appear_then_click = appear_then_click
        obj.appear = lambda target, **kwargs: (
            target is ISLAND_MAP_PORT_CHECK and 'port' in hit or target is ISLAND_CHECK)

        self.assertTrue(self.run_goto(obj, 'port'))
        self.assertEqual(clicked, [ISLAND_MAP_PORT, ISLAND_MAP_PORT_ALT])
        self.assertEqual(obj.device.click.call_args.args[0], ISLAND_MAP_CONFIRM)

    def test_port_prefers_primary_icon(self):
        obj = island()
        clicked = []
        appear_then_click, appear = destination_hit(ISLAND_MAP_PORT, ISLAND_MAP_PORT_CHECK, set())

        def record_and_click(target, **kwargs):
            clicked.append(target)
            return appear_then_click(target, **kwargs)

        obj.appear_then_click = record_and_click
        obj.appear = appear

        self.assertTrue(self.run_goto(obj, 'port'))
        self.assertEqual(clicked, [ISLAND_MAP_PORT])
        self.assertEqual(obj.device.click.call_args.args[0], ISLAND_MAP_CONFIRM)

    def test_single_icon_destination_still_works(self):
        obj = island()
        appear_then_click, appear = destination_hit(ISLAND_MAP_FARM, ISLAND_MAP_FARM_CHECK, set())
        obj.appear_then_click = appear_then_click
        obj.appear = appear

        self.assertTrue(self.run_goto(obj, 'farm'))
        self.assertEqual(obj.device.click.call_args.args[0], ISLAND_MAP_CONFIRM)

    def test_unknown_destination_raises(self):
        with self.assertRaises(ValueError):
            self.run_goto(island(), 'nowhere')


if __name__ == '__main__':
    unittest.main()
