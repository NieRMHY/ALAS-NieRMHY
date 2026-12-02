"""岛屿稳定 19 格预设（island_stable_plan）的纯逻辑测试。

用真实经济表与配方展开验证固定货架、跨店中间品和工时；同时覆盖店铺等级、
每格容量、岗位产能、未解锁与白名单缺口。所有用例只用内存配置替身，不读写
真实配置或岛屿状态文件。
"""
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from module.island.island_economy import ECONOMY_PRODUCTS, EconomyDatabase
from module.island.island_planner import (
    SHOP_TASKS,
    ShopPlan,
    config_key_values,
    shelf_options as real_shelf_options,
)
from module.island.island_stable_plan import (
    SHOP_ORDER,
    STABLE_SHELVES,
    _expand_requirements,
    stable_19_plan,
)
from module.island.island_winter_meals import business_requirements

STAFF = {
    'restaurant': (),
    'teahouse': ('Cheshire',),
    'juu_eatery': (),
    'grill': ('August',),
    'juu_coffee': ('Cheshire',),
}
POSTS = {
    'restaurant': 2,
    'teahouse': 2,
    'juu_eatery': 1,
    'grill': 1,
    'juu_coffee': 2,
}
EXPECTED_MINUTES = {
    'restaurant': 2160,
    'teahouse': 910,
    'juu_eatery': 1080,
    'grill': 1190,
    'juu_coffee': 1285,
}


class FakeConfig:
    """只读配置替身；写入方法直接失败，证明预设不改配置。"""

    def __init__(self, values=None):
        self.values = dict(values or {})

    def cross_get(self, key, default=None):
        return self.values.get(key, default)

    def cross_set(self, *args, **kwargs):
        raise AssertionError('stable_19_plan 不应写配置')

    def cross_set_many(self, *args, **kwargs):
        raise AssertionError('stable_19_plan 不应写配置')

    def update(self, *args, **kwargs):
        raise AssertionError('stable_19_plan 不应写配置')


def make_config(level='diamond', chars=None, posts=None, season='winter',
                fill_empty=True, overrides=None):
    values = {
        'IslandBusiness.IslandBusiness.ShopLevel': level,
        'IslandPlan.IslandPlan.Season': season,
        'IslandBusiness.IslandBusiness.FillEmptySlots': fill_empty,
        'IslandPlan.IslandPlan.PlanVerifiedOnly': True,
    }
    chars = STAFF if chars is None else chars
    posts = POSTS if posts is None else posts
    for shop in SHOP_ORDER:
        task, index, _ = SHOP_TASKS[shop]
        for slot, char in enumerate(chars[shop], 1):
            values[f'IslandBusiness.IslandBusinessShop{index}.Char{slot}'] = char
        values[f'{task}.{task}.PostNumber'] = posts[shop]
    values.update(overrides or {})
    return FakeConfig(values)


def all_verified():
    return {
        shop: {name for name, info in ECONOMY_PRODUCTS.items() if info['shop'] == shop}
        for shop in SHOP_ORDER
    }


class StablePlanTests(unittest.TestCase):
    def call(self, config=None, verified=None, unproducible=None):
        config = config or make_config()
        verified = all_verified() if verified is None else verified
        unproducible = set() if unproducible is None else unproducible
        if isinstance(unproducible, dict):
            loader = lambda shop: set(unproducible.get(shop, ()))
        else:
            loader = lambda shop: set(unproducible)
        with ExitStack() as stack:
            stack.enter_context(patch(
                'module.island.island_stable_plan.load_verified', return_value=verified))
            stack.enter_context(patch(
                'module.island.island_stable_plan.load_unproducible',
                side_effect=loader))
            return stable_19_plan(config)

    def test_normal_flow_matches_stable_baseline(self):
        plans = self.call()
        self.assertEqual(list(plans), list(SHOP_ORDER))
        for shop in SHOP_ORDER:
            with self.subTest(shop=shop):
                self.assertEqual(plans[shop].shelf, list(STABLE_SHELVES[shop]))
                self.assertEqual(plans[shop].shop_level, 'diamond')
                self.assertAlmostEqual(plans[shop].minutes, EXPECTED_MINUTES[shop])
                self.assertLessEqual(
                    plans[shop].minutes, plans[shop].capacity_hours * 60 * 0.85)

    def test_shelf_has_19_slots_and_126_units(self):
        plans = self.call()
        slots = sum(len(plan.shelf) for plan in plans.values())
        units = sum(qty for plan in plans.values()
                    for name, qty in plan.meals if name in plan.shelf)
        self.assertEqual(slots, 19)
        self.assertEqual(units, 126)

    def test_full_sale_ledger_excludes_intermediate_sales(self):
        plans = self.call()
        retail = {name: qty for plan in plans.values() for name, qty in plan.meals
                  if name in plan.shelf}
        gross = sum(ECONOMY_PRODUCTS[name]['price'] * qty for name, qty in retail.items())
        cost = sum(ECONOMY_PRODUCTS[name]['cost'] * qty for name, qty in retail.items())
        self.assertEqual(gross, 113170)
        self.assertAlmostEqual(cost, 11636.69)
        self.assertAlmostEqual(gross - cost, 101533.31)
        raw = EconomyDatabase().batch_materials(retail)
        needed = {'milk': 130, 'pork': 124, 'chicken': 95, 'soybean': 450, 'rice': 210,
                  'sea_cucumber': 6, 'sea_fish': 12, 'crab': 6, 'squid': 12, 'honey': 0}
        self.assertEqual({name: raw.get(name, 0) for name in needed}, needed)

    def test_missing_level_does_not_assume_diamond(self):
        config = make_config()
        del config.values['IslandBusiness.IslandBusiness.ShopLevel']
        with self.assertRaisesRegex(ValueError, '未设置.*钻石'):
            self.call(config=config)

    def test_meals_hold_only_top_level_and_required_cross_shop(self):
        plans = self.call()
        for shop in SHOP_ORDER:
            names = [name for name, _ in plans[shop].meals]
            expected = set(plans[shop].shelf)
            if shop == 'juu_coffee':
                expected.add('cheese')
            with self.subTest(shop=shop):
                self.assertEqual(set(names), expected)
                self.assertEqual(len(names), len(set(names)))
        # 同店递归原料不能被当成零售品或重复写进 Meal 槽位。
        self.assertNotIn('tofu', [n for n, _ in plans['restaurant'].meals])
        self.assertNotIn('strawberry_charlotte', [n for n, _ in plans['juu_eatery'].meals])
        self.assertNotIn('cheese', plans['juu_coffee'].shelf)
        self.assertEqual(dict(plans['juu_coffee'].meals)['cheese'], 12)

    def test_runtime_expansion_counts_direct_sales_and_recipes(self):
        plans = self.call()
        totals, unknown = business_requirements(
            make_config(overrides=config_key_values(plans)))
        self.assertEqual(unknown, set())
        self.assertEqual(totals['tofu'], 30)
        self.assertEqual(totals['tofu_meat'], 12)
        self.assertEqual(totals['lavender_tea'], 14)
        self.assertEqual(totals['strawberry_charlotte'], 6)
        self.assertEqual(totals['cheese'], 12)
        self.assertEqual(totals['stir_fried_chicken'], 14)
        self.assertEqual(totals['steak_bowl'], 14)
        self.assertEqual(totals['citrus_coffee'], 14)
        self.assertEqual(totals['strawberry_milkshake'], 14)
        for shop, minutes in EXPECTED_MINUTES.items():
            with self.subTest(shop=shop):
                own = sum(qty * ECONOMY_PRODUCTS[name]['time_min']
                          for name, qty in totals.items()
                          if ECONOMY_PRODUCTS[name]['shop'] == shop)
                self.assertAlmostEqual(own, minutes)

    def test_config_key_values_layout(self):
        values = config_key_values(self.call())
        self.assertEqual(len(values), 105)
        self.assertEqual(values['IslandBusiness.IslandBusinessShop1.Product1'], 'fo_tiao')
        self.assertEqual(values['IslandBusiness.IslandBusinessShop1.Product4'], 'None')
        self.assertEqual(values['IslandRestaurant.IslandRestaurant.MealNumber3'], 6)
        self.assertEqual(values['IslandJuuCoffee.IslandJuuCoffee.Meal5'], 'cheese')
        self.assertEqual(values['IslandJuuCoffee.IslandJuuCoffee.MealNumber5'], 12)
        self.assertEqual(values['IslandJuuEatery.IslandJuuEatery.Meal1'], 'berry_orange')

    def test_plan_does_not_write_config(self):
        config = make_config()
        before = dict(config.values)
        self.call(config)
        self.assertEqual(config.values, before)

    def test_verified_only_rejects_missing_recipe_material(self):
        verified = all_verified()
        verified['restaurant'].discard('tofu')
        with self.assertRaises(ValueError) as caught:
            self.call(verified=verified)
        message = str(caught.exception)
        self.assertIn('豆腐(tofu)', message)
        self.assertIn('白名单', message)
        self.assertIn('整单未写入', message)

    def test_verified_only_rejects_missing_cross_shop_material(self):
        verified = all_verified()
        verified['juu_coffee'].discard('cheese')
        with self.assertRaises(ValueError) as caught:
            self.call(verified=verified)
        message = str(caught.exception)
        self.assertIn('芝士(cheese)', message)
        self.assertIn('白名单', message)

    def test_all_material_gaps_are_reported_together(self):
        verified = all_verified()
        verified['restaurant'].discard('tofu')
        verified['juu_eatery'].discard('strawberry_charlotte')
        with self.assertRaises(ValueError) as caught:
            self.call(verified=verified)
        message = str(caught.exception)
        self.assertIn('豆腐(tofu)', message)
        self.assertIn('草莓夏洛特(strawberry_charlotte)', message)
        self.assertIn('整单未写入', message)

    def test_missing_shop_whitelist_rejects_whole_order(self):
        verified = all_verified()
        verified.pop('teahouse')
        with self.assertRaises(ValueError) as caught:
            self.call(verified=verified)
        message = str(caught.exception)
        self.assertIn('白熊饮品没有已验证生产白名单', message)
        self.assertIn('整单未写入', message)

    def test_unproducible_material_rejects_whole_order(self):
        with self.assertRaises(ValueError) as caught:
            self.call(unproducible={'juu_coffee': {'cheese'}})
        message = str(caught.exception)
        self.assertIn('芝士(cheese)', message)
        self.assertIn('未解锁', message)

    def test_verified_only_off_still_checks_known_locked(self):
        config = make_config(overrides={
            'IslandPlan.IslandPlan.PlanVerifiedOnly': False,
        })
        with self.assertRaises(ValueError) as caught:
            self.call(config=config, unproducible={'juu_eatery': {'strawberry_charlotte'}})
        message = str(caught.exception)
        self.assertIn('草莓夏洛特(strawberry_charlotte)', message)
        self.assertIn('未解锁', message)

    def test_non_diamond_level_is_rejected(self):
        with self.assertRaises(ValueError) as caught:
            self.call(config=make_config(level='gold'))
        message = str(caught.exception)
        self.assertIn('gold', message)
        self.assertIn('钻石', message)

    def test_per_slot_capacity_mismatch_is_rejected(self):
        cases = {
            'restaurant': (('ChaoHo',), 7, 6),
            'teahouse': ((), 6, 7),
        }
        for shop, (chars, actual, baseline) in cases.items():
            config_chars = dict(STAFF)
            config_chars[shop] = chars
            with self.subTest(shop=shop):
                with self.assertRaises(ValueError) as caught:
                    self.call(config=make_config(chars=config_chars))
                message = str(caught.exception)
                self.assertIn(f'每格容量 {actual}', message)
                self.assertIn(f'稳定基准 {baseline}', message)

    def test_post_capacity_is_rejected(self):
        posts = dict(POSTS)
        posts['restaurant'] = 1
        with self.assertRaises(ValueError) as caught:
            self.call(config=make_config(posts=posts))
        message = str(caught.exception)
        self.assertIn('岗位', message)
        self.assertIn('36.00', message)
        self.assertIn('20.4', message)
        self.assertIn('85%', message)

    def test_coffee_one_post_is_short_at_85_percent(self):
        one = dict(POSTS)
        one['juu_coffee'] = 1
        with self.assertRaises(ValueError) as caught:
            self.call(config=make_config(posts=one))
        message = str(caught.exception)
        self.assertIn('21.42', message)
        self.assertIn('20.4', message)
        self.assertIn('85%', message)

        two = dict(POSTS)
        two['juu_coffee'] = 2
        plans = self.call(config=make_config(posts=two))
        self.assertAlmostEqual(plans['juu_coffee'].minutes, 1285)
        self.assertLessEqual(
            plans['juu_coffee'].minutes,
            plans['juu_coffee'].capacity_hours * 60 * 0.85)

    def test_missing_code_product_is_rejected(self):
        with patch('module.island.island_stable_plan.code_products',
                   return_value=set()):
            with self.assertRaises(ValueError) as caught:
                self.call()
        message = str(caught.exception)
        self.assertIn('未在店铺代码中实现', message)
        self.assertIn('整单未写入', message)

    def test_retail_and_cross_shop_demand_add_up(self):
        plans = {
            'juu_coffee': ShopPlan('juu_coffee', 'diamond', None, post_number=2),
            'juu_eatery': ShopPlan('juu_eatery', 'diamond', None, post_number=1),
        }
        plans['juu_coffee'].shelf = ['cheese']
        plans['juu_coffee'].meals = [('cheese', 7)]
        plans['juu_eatery'].shelf = ['berry_orange']
        plans['juu_eatery'].meals = [('berry_orange', 6)]
        _expand_requirements(plans)
        self.assertEqual(dict(plans['juu_coffee'].meals)['cheese'], 19)
        self.assertAlmostEqual(plans['juu_coffee'].minutes, 19 * 40)

    def test_shelf_options_only_checks_retail_items(self):
        def options_without(shop, missing):
            return [name for name in real_shelf_options(shop) if name != missing]

        with patch('module.island.island_stable_plan.shelf_options',
                   side_effect=lambda shop: options_without(shop, 'cheese')):
            self.call()
        with patch('module.island.island_stable_plan.shelf_options',
                   side_effect=lambda shop: options_without(shop, 'fo_tiao')):
            with self.assertRaises(ValueError) as caught:
                self.call()
        message = str(caught.exception)
        self.assertIn('fo_tiao', message)
        self.assertIn('不在经营配置可选值内', message)

    def test_season_and_fill_empty_do_not_change_menu(self):
        winter = self.call(config=make_config(season='winter', fill_empty=True))
        summer = self.call(config=make_config(season='summer', fill_empty=False))
        for shop in SHOP_ORDER:
            with self.subTest(shop=shop):
                self.assertEqual(winter[shop].shelf, summer[shop].shelf)
                self.assertEqual(winter[shop].meals, summer[shop].meals)
                self.assertAlmostEqual(winter[shop].minutes, summer[shop].minutes)

    def test_plan_is_deterministic(self):
        first = self.call()
        second = self.call()
        for shop in SHOP_ORDER:
            with self.subTest(shop=shop):
                self.assertEqual(first[shop].shelf, second[shop].shelf)
                self.assertEqual(first[shop].meals, second[shop].meals)
                self.assertAlmostEqual(first[shop].minutes, second[shop].minutes)


if __name__ == '__main__':
    unittest.main()
