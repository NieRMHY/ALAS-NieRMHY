"""Island Business: optionally fill empty shelves with other dishes in stock.

Ported from upstream #1511, adapted to the fork:
- shelf count comes from IslandBusiness.ShopLevel, not the planner grade or PlanShelfSlots;
- candidates come only from the current run's stock-check readings;
- seasonal dishes, unfinished season tasks, reserved shelf/Meal combos and their
  intermediates are protected, but finished dishes are not blocked just because
  they use a protected ingredient (selling a finished dish does not consume it);
- an empty configured menu only tries to fill when FillEmptySlots is explicitly on.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from module.island.island_business import IslandBusiness
from module.island.island_business_fill import protected_items, shelf_slots
from module.island.island_planner import SHOP_TASKS

GRILL = '乌鱼烤肉'
GRILL_DISHES = ['roasted_skewer', 'stir_fried_chicken', 'steak_bowl',
                'crayfish_stir_fry', 'carnival', 'double_energy']
COFFEE = '啾咖啡'
COFFEE_DISHES = ['citrus_coffee', 'strawberry_milkshake', 'morning_light',
                 'wake_up_call', 'fruity_fruitier', 'cheese']
TASKS = {index: task for task, index, _ in SHOP_TASKS.values()}


def make_item(name):
    return {'name': name, 'button': Mock(file='x')}


def make_config(products=None, meals=None, level='diamond', season='winter'):
    """最小配置：Product/Meal 键与 business_requirements 的读取路径一致。"""
    values = {
        'IslandBusiness.IslandBusiness.ShopLevel': level,
        'IslandPlan.IslandPlan.Season': season,
    }
    for index, names in (products or {}).items():
        for slot, name in enumerate(names, 1):
            values[f'IslandBusiness.IslandBusinessShop{index}.Product{slot}'] = name
    for index, slots in (meals or {}).items():
        task = TASKS[index]
        for slot, (name, number) in enumerate(slots.items(), 1):
            values[f'{task}.{task}.Meal{slot}'] = name
            values[f'{task}.{task}.MealNumber{slot}'] = number
    return SimpleNamespace(
        IslandBusiness_ShopLevel=level,
        cross_get=lambda key, default=None: values.get(key, default),
    )


class FillProtectionTest(unittest.TestCase):
    def test_shelf_slots_only_use_shop_level(self):
        config = SimpleNamespace(IslandBusiness_ShopLevel='silver', PlanShelfSlots=5)
        self.assertEqual(shelf_slots(config), 2)
        for level, slots in (('bronze', 2), ('silver', 2), ('gold', 3), ('diamond', 4)):
            config.IslandBusiness_ShopLevel = level
            self.assertEqual(shelf_slots(config), slots)
        for level in (None, '', 'mythic'):
            config.IslandBusiness_ShopLevel = level
            self.assertIsNone(shelf_slots(config))

    def test_configured_shelf_cheese_is_protected(self):
        # 啾啾简餐的草莓夏洛特要用咖啡店芝士：芝士本身是中间品，不能补到咖啡货架
        config = make_config(products={'3': ['strawberry_charlotte']}, season='winter')
        protected, ready = protected_items(config, COFFEE, [], 'winter')
        self.assertTrue(ready)
        self.assertIn('strawberry_charlotte', protected)
        self.assertIn('cheese', protected)
        # 成品用了芝士，但卖成品不会再消耗芝士：不反向拦截
        self.assertNotIn('wake_up_call', protected)
        self.assertNotIn('berry_orange', protected)

    def test_active_winter_task_protects_cheese_but_not_finished_dish(self):
        config = make_config(season='winter')
        with patch('module.island.island_business_fill.read_slots',
                   return_value=[{'item': 'strawberry_charlotte',
                                  'need': 25, 'done': False}]):
            protected, ready = protected_items(config, COFFEE, [], 'winter')
        self.assertTrue(ready)
        self.assertIn('strawberry_charlotte', protected)
        self.assertIn('cheese', protected)  # 跨店任务原料
        self.assertNotIn('wake_up_call', protected)
        self.assertNotIn('berry_orange', protected)

    def test_all_seasonal_items_are_protected(self):
        config = make_config(season='spring')
        protected, ready = protected_items(config, '有鱼餐馆', [], 'spring')
        self.assertTrue(ready)
        self.assertIn('double_bamboo_shoots', protected)  # 当季
        self.assertIn('persimmon_cake', protected)  # 秋季
        self.assertIn('shiitake_chicken_soup', protected)  # 冬季
        self.assertNotIn('tofu_combo', protected)  # 常驻菜

    def test_reserved_meal_protects_cross_shop_intermediate(self):
        config = make_config(meals={'5': {'strawberry_charlotte': 25}}, season='spring')
        protected, ready = protected_items(config, COFFEE, [], 'spring')
        self.assertTrue(ready)
        self.assertIn('cheese', protected)
        # 成品用了芝士不代表它本身是储备，不能反向拦截
        self.assertNotIn('wake_up_call', protected)
        self.assertNotIn('morning_light', protected)

    def test_configured_combo_protects_its_ingredients(self):
        config = make_config(products={'1': ['tofu_combo']}, season='spring')
        protected, ready = protected_items(config, '有鱼餐馆', [], 'spring')
        self.assertTrue(ready)
        self.assertIn('tofu_meat', protected)
        self.assertIn('cabbage_tofu', protected)

    def test_finished_dish_using_reserved_base_material_is_allowed(self):
        # 醒神套餐在货架上，芝士/牛奶作为原料被保留；但早晨拿铁也是牛奶成品，
        # 卖它不会再消耗牛奶，不能因为共用基础原料就反向拦截。
        config = make_config(products={'5': ['wake_up_call']}, season='spring')
        protected, ready = protected_items(
            config, COFFEE, [{'name': 'wake_up_call'}], 'spring')
        self.assertTrue(ready)
        self.assertIn('milk', protected)
        self.assertNotIn('morning_light', protected)

    def test_unknown_recipe_skips_fill(self):
        config = make_config(products={'1': ['unknown_dish']}, season='spring')
        _, ready = protected_items(config, '有鱼餐馆', [], 'spring')
        self.assertFalse(ready)

    def test_bad_meal_number_skips_fill(self):
        config = make_config(meals={'1': {'tofu_combo': 'bad'}}, season='spring')
        _, ready = protected_items(config, '有鱼餐馆', [], 'spring')
        self.assertFalse(ready)

    def test_reserve_error_skips_fill(self):
        config = make_config(season='spring')
        with patch('module.island.island_business_fill.business_requirements',
                   side_effect=RuntimeError('recipe cycle')):
            _, ready = protected_items(config, '有鱼餐馆', [], 'spring')
        self.assertFalse(ready)

    def test_season_task_materials_use_current_season(self):
        # current_season 是初始化后维护的字段；season 可能是旧值，不能拿错赛季
        business = self.make_bare_business()
        business.current_season = 'winter'
        business.season = 'spring'
        with patch('module.island.island_business.protected_items',
                   return_value=(set(), True)) as protect:
            business._fill_protected_items(GRILL)
        self.assertEqual(protect.call_args.args[3], 'winter')

    @staticmethod
    def make_bare_business():
        with patch.object(IslandBusiness, '__init__', lambda self: None):
            business = IslandBusiness()
        business.config = make_config(season='spring')
        business.active_products = {GRILL: []}
        business.current_season = 'spring'
        business.season = 'spring'
        return business


class FillEmptyShelvesTest(unittest.TestCase):
    def setUp(self):
        patcher = patch('module.island.island_business.logger')
        self.logger = patcher.start()
        self.addCleanup(patcher.stop)

    def make_business(self, stock, fill=True, level='silver',
                      configured=('steak_bowl', 'double_energy'),
                      primary_matches=('steak_bowl',), season='spring',
                      shop=GRILL, products=None, config=None):
        with patch.object(IslandBusiness, '__init__', lambda self: None):
            business = IslandBusiness()
        business.config = config or make_config(level=level, season=season)
        business.config.IslandBusiness_FillEmptySlots = fill
        business.config.IslandBusiness_StockCheck = True
        # 方案生成器的格数不能被经营补位当成货架上限
        business.config.PlanShelfSlots = 5
        business.device = Mock()
        business.current_season = season
        business.season = season
        pool = products or (GRILL_DISHES if shop == GRILL else COFFEE_DISHES)
        business.shop_products = {shop: [make_item(name) for name in pool]}
        business.active_products = {
            shop: [p for p in business.shop_products[shop] if p['name'] in configured],
        }
        business.shop_stock_counts = {shop: dict(stock)}
        business.areas = {
            name: (600 + index * 100, 220, 680 + index * 100, 300)
            for index, name in enumerate(pool)
        }
        business.match_areas = dict(business.areas)
        business.primary_matches = set(primary_matches)
        business.clicked = []
        business._match_business_product = lambda p: (
            (0.9, business.match_areas[p['name']])
            if p['name'] in business.match_areas else None
        )
        business._click_matched_business_product = (
            lambda p, sim, area: business.clicked.append(p['name'])
        )
        business._click_business_product = lambda p, areas=(): (
            IslandBusiness._click_business_product(business, p, areas)
            if p['name'] in business.primary_matches else None
        )
        return business

    def test_option_off_keeps_primary_selection(self):
        business = self.make_business(
            {'steak_bowl': 5, 'carnival': 16}, fill=False)
        self.assertEqual(business._select_business_product(GRILL), 1)
        self.assertEqual(business.clicked, ['steak_bowl'])

    def test_traditional_mode_keeps_unconfigured_menu_fallback(self):
        business = self.make_business({'carnival': 16})
        business.batch_enabled = False
        del business.active_products[GRILL]
        self.assertEqual(business._select_business_product(GRILL), 1)
        self.assertEqual(business.clicked, ['steak_bowl'])

    def test_two_configured_icons_at_one_location_count_once(self):
        business = self.make_business({'carnival': 16}, primary_matches=('steak_bowl', 'double_energy'))
        business.match_areas['double_energy'] = business.areas['steak_bowl']
        self.assertEqual(business._select_business_product(GRILL), 2)
        self.assertEqual(business.clicked, ['steak_bowl', 'carnival'])

    def test_grill_combo_intermediates_are_kept_but_another_ready_dish_can_fill(self):
        menu = ('double_energy', 'carnival')
        config = make_config(products={'4': menu})
        for available, expected in ((-1, set(menu)), (9, {*menu, 'crayfish_stir_fry'})):
            with self.subTest(available=available):
                stock = {name: 7 for name in GRILL_DISHES}
                stock['crayfish_stir_fry'] = available
                business = self.make_business(stock, configured=menu, primary_matches=menu,
                                              season='winter', config=config)
                self.assertEqual(business._select_business_product(GRILL), len(expected))
                self.assertEqual(set(business.clicked), expected)

    def test_empty_shelf_gets_the_most_profitable_stock(self):
        business = self.make_business({
            'steak_bowl': 5, 'carnival': 16, 'crayfish_stir_fry': 15,
            'stir_fried_chicken': 7, 'roasted_skewer': 6, 'double_energy': 0,
        })
        self.assertEqual(business._select_business_product(GRILL), 2)
        # 配置餐品先选，再按利润/分钟补位：烤肉狂欢(71.7) > 炒龙虾(39.7)
        self.assertEqual(business.clicked, ['steak_bowl', 'carnival'])

    def test_full_shelves_add_nothing(self):
        business = self.make_business(
            {'steak_bowl': 5, 'double_energy': 5, 'carnival': 16},
            primary_matches=('steak_bowl', 'double_energy'))
        self.assertEqual(business._select_business_product(GRILL), 2)
        self.assertEqual(business.clicked, ['steak_bowl', 'double_energy'])

    def test_unknown_stock_adds_nothing(self):
        business = self.make_business({
            'steak_bowl': -1, 'carnival': -1, 'crayfish_stir_fry': -1,
            'stir_fried_chicken': -1, 'roasted_skewer': -1,
        })
        self.assertEqual(business._select_business_product(GRILL), 1)
        self.assertEqual(business.clicked, ['steak_bowl'])

    def test_missing_stock_readings_add_nothing(self):
        business = self.make_business({'steak_bowl': 5, 'carnival': 16})
        business.shop_stock_counts = {}
        self.assertEqual(business._select_business_product(GRILL), 1)
        self.assertEqual(business.clicked, ['steak_bowl'])

    def test_stock_check_off_adds_nothing(self):
        business = self.make_business({'steak_bowl': 5, 'carnival': 16})
        business.config.IslandBusiness_StockCheck = False
        self.assertEqual(business._select_business_product(GRILL), 1)
        self.assertEqual(business.clicked, ['steak_bowl'])

    def test_no_candidates_adds_nothing(self):
        business = self.make_business({'steak_bowl': 5})
        self.assertEqual(business._select_business_product(GRILL), 1)
        self.assertEqual(business.clicked, ['steak_bowl'])

    def test_unknown_shop_level_adds_nothing(self):
        for level in (None, 'mythic', ''):
            business = self.make_business({
                'steak_bowl': 5, 'carnival': 16}, level=level)
            self.assertEqual(business._select_business_product(GRILL), 1)
            self.assertEqual(business.clicked, ['steak_bowl'])

    def test_gold_shop_fills_three_shelves(self):
        business = self.make_business({
            'steak_bowl': 5, 'carnival': 16, 'crayfish_stir_fry': 15,
            'stir_fried_chicken': 7,
        }, level='gold')
        self.assertEqual(business._select_business_product(GRILL), 3)
        self.assertEqual(business.clicked,
                         ['steak_bowl', 'carnival', 'crayfish_stir_fry'])

    def test_configured_dish_is_not_retried_as_fallback(self):
        # 配置里能量双拼套餐没匹配到（没选上），候补不能因为库存里有就重复点它
        business = self.make_business({
            'steak_bowl': 5, 'double_energy': 5, 'carnival': 16,
        })
        self.assertEqual(business._select_business_product(GRILL), 2)
        self.assertEqual(business.clicked, ['steak_bowl', 'carnival'])

    def test_same_icon_position_is_not_clicked_twice(self):
        business = self.make_business({'steak_bowl': 5, 'carnival': 16,
                                       'crayfish_stir_fry': 15})
        carnival = business._find_product_by_name(GRILL, 'carnival')
        crayfish = business._find_product_by_name(GRILL, 'crayfish_stir_fry')
        business.stocked_candidates = Mock(return_value=[carnival, crayfish])
        # 烤肉狂欢的模板误匹配到已选的牛排盖饭位置
        business.match_areas['carnival'] = business.areas['steak_bowl']
        self.assertEqual(business._select_business_product(GRILL), 2)
        self.assertEqual(business.clicked, ['steak_bowl', 'crayfish_stir_fry'])

    def test_protected_cheese_is_skipped_but_finished_dish_is_allowed(self):
        # 真实数据：咖啡店醒神套餐要用芝士，但成品本身不是储备，可以补位
        config = make_config(meals={'5': {'strawberry_charlotte': 25}}, season='winter')
        business = self.make_business({
            'morning_light': 5, 'cheese': 10, 'wake_up_call': 5,
        }, configured=('morning_light',), primary_matches=('morning_light',),
            season='winter', shop=COFFEE, config=config)
        self.assertEqual(business._select_business_product(COFFEE), 2)
        self.assertEqual(business.clicked, ['morning_light', 'wake_up_call'])

    def test_protected_cheese_is_not_selected_even_if_only_candidate(self):
        config = make_config(meals={'5': {'strawberry_charlotte': 25}}, season='winter')
        business = self.make_business({
            'morning_light': 5, 'cheese': 10,
        }, configured=('morning_light',), primary_matches=('morning_light',),
            season='winter', shop=COFFEE, config=config)
        self.assertEqual(business._select_business_product(COFFEE), 1)
        self.assertEqual(business.clicked, ['morning_light'])

    def test_empty_menu_fill_off_keeps_legacy_none(self):
        business = self.make_business({'carnival': 16}, fill=False)
        business.active_products[GRILL] = []
        self.assertIsNone(business._select_business_product(GRILL))
        self.assertEqual(business.clicked, [])

    def test_empty_menu_fill_on_uses_stock(self):
        business = self.make_business({'carnival': 16})
        business.active_products[GRILL] = []
        self.assertEqual(business._select_business_product(GRILL), 1)
        self.assertEqual(business.clicked, ['carnival'])

    def test_unconfigured_menu_fill_on_uses_stock(self):
        business = self.make_business({'carnival': 16})
        del business.active_products[GRILL]
        self.assertEqual(business._select_business_product(GRILL), 1)
        self.assertEqual(business.clicked, ['carnival'])

    def test_unconfigured_menu_fill_off_uses_all_products(self):
        # 开关关闭时保留原来的「未配置使用全部商品」行为
        business = self.make_business({'steak_bowl': 5, 'carnival': 16}, fill=False)
        del business.active_products[GRILL]
        self.assertEqual(business._select_business_product(GRILL), 1)
        self.assertEqual(business.clicked, ['steak_bowl'])

    def test_empty_menu_fill_on_without_stock_returns_zero(self):
        business = self.make_business({})
        business.active_products[GRILL] = []
        self.assertEqual(business._select_business_product(GRILL), 0)
        self.assertEqual(business.clicked, [])

    def test_empty_menu_fill_on_without_stock_check_returns_zero(self):
        business = self.make_business({'carnival': 16})
        business.active_products[GRILL] = []
        business.config.IslandBusiness_StockCheck = False
        self.assertEqual(business._select_business_product(GRILL), 0)
        self.assertEqual(business.clicked, [])

    def test_reserve_error_keeps_primary_selection(self):
        business = self.make_business({'steak_bowl': 5, 'carnival': 16})
        with patch('module.island.island_business_fill.business_requirements',
                   side_effect=RuntimeError('recipe cycle')):
            self.assertEqual(business._select_business_product(GRILL), 1)
        self.assertEqual(business.clicked, ['steak_bowl'])

    def test_missing_current_season_skips_fill(self):
        config = make_config(season=None)
        business = self.make_business(
            {'steak_bowl': 5, 'carnival': 16}, config=config)
        business.current_season = None
        business.season = None
        self.assertEqual(business._select_business_product(GRILL), 1)
        self.assertEqual(business.clicked, ['steak_bowl'])

    def test_invalid_current_season_skips_fill(self):
        config = make_config(season='mythic')
        business = self.make_business(
            {'steak_bowl': 5, 'carnival': 16}, config=config)
        business.current_season = 'mythic'
        business.season = 'mythic'
        self.assertEqual(business._select_business_product(GRILL), 1)
        self.assertEqual(business.clicked, ['steak_bowl'])


if __name__ == '__main__':
    unittest.main()
