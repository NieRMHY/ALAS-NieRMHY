"""15章策略移动：确认弹窗优先于点击目标格，确认后残留控件不重复点。"""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, call, patch

from campaign.campaign_main.campaign_15_base import CampaignBase


class FakeMobMove:
    _mob_move = CampaignBase._mob_move


class TestCampaign15MobMove(TestCase):
    def test_confirm_precedes_click_and_lingering_controls_are_ignored(self):
        """旧截图里确认框与移动控件重叠、确认后控件残留，都不再点目标格。"""
        fake = FakeMobMove()
        fake.map = {('A', 1): object(), ('B', 1): object()}
        fake.camera = (0, 0)
        fake.device = SimpleNamespace(image=None, screenshot=Mock(), click=Mock())
        fake.view = SimpleNamespace(update=Mock())
        fake.in_sight = Mock()
        fake.convert_global_to_local = lambda location: SimpleNamespace(
            predict_mob_move_icon=lambda: True)
        fake.is_in_strategy_mob_move = Mock(return_value=True)
        # 第一帧确认框与控件同时可见；第二帧只剩残留控件；第三帧回到地图。
        fake.appear = Mock(side_effect=[False, False, True])
        fake.handle_popup_confirm = Mock(side_effect=[True, False])

        with patch('campaign.campaign_main.campaign_15_base.location_ensure',
                   side_effect=lambda value: value), \
                patch('campaign.campaign_main.campaign_15_base.SelectedGrids') as selected, \
                patch('campaign.campaign_main.campaign_15_base.Timer') as timer:
            selected.return_value.sort_by_camera_distance.return_value = [None, None]
            timer.return_value.reached.return_value = True
            fake._mob_move(('A', 1), ('B', 1))

        fake.device.click.assert_not_called()
        self.assertEqual(fake.device.screenshot.call_count, 2)
        self.assertEqual(fake.handle_popup_confirm.call_args_list,
                         [call('MOB_MOVE'), call('MOB_MOVE')])
        self.assertEqual(fake.is_in_strategy_mob_move.call_count, 1)

