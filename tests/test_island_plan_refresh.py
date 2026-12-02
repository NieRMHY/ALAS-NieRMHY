"""
岛屿计划总览「刷新方案」开关的离线测试：配置键映射 + 一次性开关语义。
"""
import os
import tempfile
import unittest
from unittest.mock import patch

import module.island.island_planner as planner
from module.island.island_planner import config_key_values, plan_all
from module.island.island_plan_refresh import refresh_plan_if_requested


class FakeConfig:
    """最小配置替身：记录 cross_set 的值，模拟一次性开关。"""

    def __init__(self, values=None):
        self.values = dict(values or {})
        self.saved = 0

    def cross_get(self, keys, default=None):
        return self.values.get(keys, default)

    def cross_set(self, keys, value):
        self.values[keys] = value

    def cross_set_many(self, values):
        self.values.update(values)

    def update(self):
        self.saved += 1


class TestConfigKeyValues(unittest.TestCase):

    def setUp(self):
        fd, path = tempfile.mkstemp(suffix='.json')
        os.close(fd)
        os.remove(path)
        self._orig = planner.UNPRODUCIBLE_FILE
        planner.UNPRODUCIBLE_FILE = path

    def tearDown(self):
        try:
            os.remove(planner.UNPRODUCIBLE_FILE)
        except OSError:
            pass
        planner.UNPRODUCIBLE_FILE = self._orig

    def test_keys_cover_all_slots(self):
        values = config_key_values(plan_all(shops=['grill'], season='autumn'))
        self.assertIn('IslandGrill.IslandGrill.Meal1', values)
        self.assertIn('IslandGrill.IslandGrill.MealNumber1', values)
        self.assertGreaterEqual(values['IslandGrill.IslandGrill.MealNumber1'], 2)
        # 上架清单必须写在经营端分组下（顶层路径 ALAS 不读）
        self.assertIn('IslandBusiness.IslandBusinessShop4.Product1', values)
        self.assertNotIn('IslandBusinessShop4.Product1', values)

    def test_empty_slots_cleared(self):
        values = config_key_values(plan_all(shops=['grill'], season='autumn',
                                            extra_exclude={'grill': {'crayfish_stir_fry'}}))
        self.assertEqual(values['IslandGrill.IslandGrill.Meal8'], 'None')


class TestRefreshSwitch(unittest.TestCase):

    def setUp(self):
        # 刷新会写「上次自动生成的上架清单」，指到临时文件，别落到工作区里
        import module.island.island_plan_refresh as refresh
        fd, path = tempfile.mkstemp(suffix='.json')
        os.close(fd)
        os.remove(path)
        self._orig_generated = refresh.GENERATED_FILE
        refresh.GENERATED_FILE = path

    def tearDown(self):
        import module.island.island_plan_refresh as refresh
        try:
            os.remove(refresh.GENERATED_FILE)
        except OSError:
            pass
        refresh.GENERATED_FILE = self._orig_generated

    def test_noop_when_switch_off(self):
        config = FakeConfig()
        self.assertFalse(refresh_plan_if_requested(config))
        self.assertEqual(config.values, {})
        self.assertEqual(config.saved, 0)

    # Add by MHY, 冬季缺少经济与任务数据时消费一次性请求，但不覆盖用户方案。
    def test_winter_refresh_preserves_manual_settings(self):
        config = FakeConfig({
            'IslandPlan.IslandPlan.RefreshPlan': True,
            'IslandPlan.IslandPlan.Season': 'winter',
            'IslandRestaurant.IslandRestaurant.Meal1': 'shiitake_chicken_soup',
            'IslandRestaurant.IslandRestaurant.MealNumber1': 37,
            'IslandBusiness.IslandBusinessShop1.Product1': 'green_jujube_porridge',
            'IslandRestaurant.IslandRestaurantNextTask.AwayCook': 'shiitake_chicken_soup',
        })
        expected = dict(config.values)
        expected['IslandPlan.IslandPlan.RefreshPlan'] = False
        with patch('module.island.island_plan_refresh.current_progress') as progress, \
                patch('module.island.island_plan_refresh.plan_all') as plan, \
                patch('module.island.island_plan_refresh.save_generated') as save:
            self.assertFalse(refresh_plan_if_requested(config))
        self.assertEqual(config.values, expected)
        self.assertEqual(config.saved, 1)
        progress.assert_not_called()
        plan.assert_not_called()
        save.assert_not_called()

    # Add by MHY, 2026-11-10：过季任务不产生缺口，一次性刷新请求也不能改写营业方案。
    def test_retired_season_refresh_preserves_manual_settings(self):
        config = FakeConfig({
            'IslandPlan.IslandPlan.RefreshPlan': True,
            'IslandPlan.IslandPlan.Season': 'autumn',
            'IslandRestaurant.IslandRestaurant.Meal1': 'salad',
            'IslandRestaurant.IslandRestaurant.MealNumber1': 37,
            'IslandBusiness.IslandBusinessShop1.Product1': 'apple_juice',
            'IslandRestaurant.IslandRestaurantNextTask.AwayCook': 'salad',
        })
        expected = dict(config.values)
        expected['IslandPlan.IslandPlan.RefreshPlan'] = False
        with patch('module.island.island_plan_refresh.current_progress') as progress, \
                patch('module.island.island_plan_refresh.plan_all') as plan, \
                patch('module.island.island_plan_refresh.save_generated') as save:
            self.assertFalse(refresh_plan_if_requested(config))
        self.assertEqual(config.values, expected)
        self.assertEqual(config.saved, 1)
        progress.assert_not_called()
        plan.assert_not_called()
        save.assert_not_called()

    def test_refresh_writes_and_resets(self):
        config = FakeConfig({
            'IslandPlan.IslandPlan.RefreshPlan': True,
            # Add by MHY, 2026-11-10：秋季已过季，刷新写入路径改用 spring 覆盖
            'IslandPlan.IslandPlan.Season': 'spring',
            'IslandPlan.IslandPlan.PlanVerifiedOnly': False,
            'IslandPlan.IslandPlan.PlanMineVerified': False,
            'IslandPlan.IslandPlan.PlanShelfSlots': 5,
        })
        self.assertTrue(refresh_plan_if_requested(config))
        # 已写入生产与上架清单
        self.assertIn('IslandRestaurant.IslandRestaurant.Meal1', config.values)
        self.assertIn('IslandBusiness.IslandBusinessShop1.Product1', config.values)
        # 一次性：开关自动复位并落盘
        self.assertFalse(config.values['IslandPlan.IslandPlan.RefreshPlan'])
        self.assertGreaterEqual(config.saved, 1)

    def test_开关复位后不再触发(self):
        config = FakeConfig({'IslandPlan.IslandPlan.RefreshPlan': True,
                             'IslandPlan.IslandPlan.PlanMineVerified': False})
        refresh_plan_if_requested(config)
        saved_before = config.saved
        self.assertFalse(refresh_plan_if_requested(config))
        self.assertEqual(config.saved, saved_before)


class TestStable19Switch(unittest.TestCase):
    def test_winter_applies_exact_menu_once_and_preserves_other_settings(self):
        from module.island.island_plan_refresh import REFRESH_KEY, STABLE_19_KEY

        preserved = {
            'IslandPlan.IslandPlan.Season': 'winter',
            'IslandPlan.IslandPlan.PlanVerifiedOnly': False,
            'IslandBusiness.IslandBusiness.ShopLevel': 'diamond',
            'IslandBusiness.IslandBusinessShop2.Char1': 'Cheshire',
            'IslandBusiness.IslandBusinessShop4.Char1': 'August',
            'IslandBusiness.IslandBusinessShop5.Char1': 'Cheshire',
            'IslandBusiness.IslandBusiness.FillEmptySlots': True,
            'IslandBusiness.IslandBusiness.Batch1Shops': [4, 1, 5],
            'IslandRestaurant.IslandRestaurantNextTask.AwayCook': 'tofu',
            'IslandSeasonPlan.IslandSeasonPlan.Need_strawberry_charlotte': 25,
        }
        config = FakeConfig({**preserved, STABLE_19_KEY: True, REFRESH_KEY: True,
                             'IslandBusiness.IslandBusinessShop1.Product4': 'hearty_meal',
                             'IslandRestaurant.IslandRestaurant.Meal8': 'hearty_meal',
                             'IslandRestaurant.IslandRestaurant.MealNumber8': 19})
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch('module.island.island_plan_refresh.GENERATED_FILE', os.path.join(tmp, 'shelves.json')),
            patch('module.island.island_stable_plan.load_unproducible', return_value=set()),
            patch('module.island.island_plan_refresh.plan_all') as generic,
            patch.object(config, 'cross_set_many', wraps=config.cross_set_many) as write,
        ):
            self.assertTrue(refresh_plan_if_requested(config))
            self.assertFalse(refresh_plan_if_requested(config))
            from module.island.island_plan_refresh import _manual_shelf
            self.assertEqual(_manual_shelf(config), {})
            config.cross_set('IslandBusiness.IslandBusinessShop1.Product4', 'hearty_meal')
            self.assertIn('hearty_meal', _manual_shelf(config)['restaurant'])
        generic.assert_not_called()
        write.assert_called_once()
        changes = write.call_args.args[0]
        self.assertEqual(len(changes), 5 * (8 * 2 + 5) + 2)
        self.assertIs(changes[STABLE_19_KEY], False)
        self.assertIs(changes[REFRESH_KEY], False)
        self.assertEqual(changes['IslandBusiness.IslandBusinessShop1.Product4'], 'None')
        self.assertEqual(changes['IslandRestaurant.IslandRestaurant.Meal8'], 'None')
        self.assertEqual(changes['IslandRestaurant.IslandRestaurant.MealNumber8'], 0)
        self.assertEqual(changes['IslandJuuCoffee.IslandJuuCoffee.Meal5'], 'cheese')
        self.assertEqual(changes['IslandJuuCoffee.IslandJuuCoffee.MealNumber5'], 12)
        shelves = [v for k, v in changes.items() if '.Product' in k and v != 'None']
        self.assertEqual(len(shelves), 19)
        self.assertNotIn('strawberry_charlotte', shelves)
        self.assertNotIn('cheese', shelves)
        for key, value in preserved.items():
            self.assertNotIn(key, changes)
            self.assertEqual(config.values[key], value)

    def test_failed_preset_consumes_requests_without_changing_menus(self):
        from module.island.island_plan_refresh import REFRESH_KEY, STABLE_19_KEY

        original = {'IslandBusiness.IslandBusiness.ShopLevel': 'silver',
                    'IslandBusiness.IslandBusinessShop1.Product2': 'salad',
                    'IslandRestaurant.IslandRestaurant.MealNumber4': 38,
                    'IslandPlan.IslandPlan.PlanMineVerified': False}
        config = FakeConfig({**original, STABLE_19_KEY: True, REFRESH_KEY: True})
        with (
            patch('module.island.island_plan_refresh.plan_all') as generic,
            patch('module.island.island_plan_refresh.save_generated') as provenance,
        ):
            self.assertFalse(refresh_plan_if_requested(config))
            self.assertFalse(refresh_plan_if_requested(config))
        generic.assert_not_called()
        provenance.assert_not_called()
        self.assertEqual(config.values, {**original, STABLE_19_KEY: False, REFRESH_KEY: False})

    def test_winter_gap_refresh_alone_never_applies_stable_preset(self):
        from module.island.island_plan_refresh import REFRESH_KEY, STABLE_19_KEY

        config = FakeConfig({REFRESH_KEY: True, STABLE_19_KEY: False,
                             'IslandPlan.IslandPlan.Season': 'winter'})
        with patch('module.island.island_stable_plan.stable_19_plan') as preset:
            self.assertFalse(refresh_plan_if_requested(config))
        preset.assert_not_called()


class TestExtraMealsSwitch(unittest.TestCase):
    """PlanExtraMeals（额外餐品排产，默认关）被读取并透传给 plan_all。

    销量封顶口径下不在货架上的商品卖不掉，额外餐品循环只会占满槽位、把赛季囤积
    挤掉，所以默认必须关闭；配置里显式打开才排。
    """

    def setUp(self):
        import module.island.island_plan_refresh as refresh
        self.refresh = refresh
        fd, path = tempfile.mkstemp(suffix='.json')
        os.close(fd)
        os.remove(path)
        self._orig_generated = refresh.GENERATED_FILE
        refresh.GENERATED_FILE = path

    def tearDown(self):
        try:
            os.remove(self.refresh.GENERATED_FILE)
        except OSError:
            pass
        self.refresh.GENERATED_FILE = self._orig_generated

    def _refresh_with(self, extra):
        values = {
            'IslandPlan.IslandPlan.RefreshPlan': True,
            # Add by MHY, 2026-11-10：秋季已过季，用 spring 验证透传逻辑
            'IslandPlan.IslandPlan.Season': 'spring',
            # 别去挖真实日志更新白名单，测试不该动工作区里的名单文件
            'IslandPlan.IslandPlan.PlanMineVerified': False,
            'IslandPlan.IslandPlan.PlanVerifiedOnly': False,
        }
        if extra:
            values['IslandPlan.IslandPlan.PlanExtraMeals'] = extra
        config = FakeConfig(values)
        with patch.object(self.refresh, 'plan_all', return_value={}) as plan_all:
            self.assertTrue(refresh_plan_if_requested(config))
        return plan_all.call_args

    def test_default_off(self):
        """配置里没有该键时按关闭处理"""
        call = self._refresh_with(None)
        self.assertFalse(call.kwargs['extra_meals'])

    def test_switch_on_passed_through(self):
        call = self._refresh_with(True)
        self.assertTrue(call.kwargs['extra_meals'])


if __name__ == '__main__':
    unittest.main()
