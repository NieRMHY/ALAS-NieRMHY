"""
岛屿经济库离线测试：商品经济数据与查询（不连游戏，纯逻辑验证）。

方案生成相关测试见 test_island_planner.py。
"""
import os
import tempfile
import unittest

import module.island.island_planner as planner
from module.island.island_economy import (
    BASE_MATERIALS,
    EconomyDatabase,
    ECONOMY_PRODUCTS,
    ECONOMY_SHOPS,
)
from module.island.island_winter_recipes import WINTER_MEAL_RECIPES


class TestEconomyDatabase(unittest.TestCase):
    """经济数据完整性与查询 API"""

    def test_data_coverage(self):
        """五家餐饮店都有数据，且每条数据字段完整"""
        shops_with_data = {v['shop'] for v in ECONOMY_PRODUCTS.values()}
        for shop in ECONOMY_SHOPS:
            self.assertIn(shop, shops_with_data, f'{shop} 缺少经济数据')
        for name, info in ECONOMY_PRODUCTS.items():
            self.assertIn('cn_name', info)
            self.assertIn('materials', info)
            self.assertGreater(info['time_min'], 0, f'{name} 时间非法')
            self.assertGreater(info['price'], 0, f'{name} 售价非法')
            self.assertGreaterEqual(info['profit'], 0, f'{name} 利润为负')

    def test_shop_of_each_product_is_known(self):
        for name, info in ECONOMY_PRODUCTS.items():
            self.assertIn(info['shop'], ECONOMY_SHOPS, f'{name} 店铺未知')

    def test_profit_per_min_ranking(self):
        """莓果香橙甜点组与花香果韵应是全库利润/分钟前二（wiki 结论）"""
        db = EconomyDatabase()
        top = db.sort_by_profit(list(ECONOMY_PRODUCTS.keys()))[:2]
        self.assertIn('berry_orange', top)
        self.assertIn('floral_fruity', top)

    def test_recommend_products_excludes_off_season(self):
        """非当季限定品不进推荐"""
        db = EconomyDatabase(season='autumn')
        names = [p['name'] for p in db.recommend_products('restaurant', season='autumn', top=20)]
        self.assertNotIn('double_bamboo_shoots', names)  # 春季限定
        self.assertIn('tofu_combo', names)               # 常驻

    def test_recommend_products_includes_current_season(self):
        db = EconomyDatabase(season='autumn')
        names = [p['name'] for p in db.recommend_products('restaurant', season='autumn', top=20)]
        self.assertIn('matsutake_chicken_soup', names)   # 秋季限定

    def test_filter_products(self):
        db = EconomyDatabase(season='spring')
        kept = db.filter_products(
            ['double_bamboo_shoots', 'tofu_combo', 'matsutake_chicken_soup'], season='spring')
        self.assertEqual(kept, ['double_bamboo_shoots', 'tofu_combo'])

    def test_expand_materials_recursive(self):
        """套餐递归分解到基础食材（经典豆腐套餐×7 → 大豆/鲜肉/白菜）"""
        db = EconomyDatabase()
        mats = db.expand_materials('tofu_combo', 7)
        self.assertEqual(mats['soybean'], 315)
        self.assertEqual(mats['pork'], 7)
        self.assertEqual(mats['chinese_cabbage'], 42)

    def test_batch_materials(self):
        db = EconomyDatabase()
        mats = db.batch_materials({'tofu_combo': 1, 'hearty_meal': 1})
        # tofu_combo → (tofu_meat(tofu×2) + cabbage_tofu(tofu×1)) = soybean 30+15
        # hearty_meal → (omurice + tofu×1) = soybean 15；合计 60
        self.assertEqual(mats['soybean'], 60)
        self.assertEqual(mats['pork'], 1)
        self.assertEqual(mats['egg'], 4)

    def test_shop_capacity_levels(self):
        self.assertEqual(EconomyDatabase.shop_capacity('bronze'), (2, 5, 10))
        self.assertEqual(EconomyDatabase.shop_capacity('silver'), (2, 6, 12))
        self.assertEqual(EconomyDatabase.shop_capacity('gold'), (3, 6, 18))
        self.assertEqual(EconomyDatabase.shop_capacity('diamond'), (4, 6, 24))

    def test_shop_capacity_boost_char(self):
        """长风全店每格+1"""
        slots, per_slot, cap = EconomyDatabase.shop_capacity('diamond', ['ChangFeng'])
        self.assertEqual(per_slot, 7)
        self.assertEqual(cap, 28)

    def test_sales_boost(self):
        """有鱼+肇和 10%；白熊+柴郡 5%；简餐+海伦娜/欧根可叠加到 20%"""
        db = EconomyDatabase()
        self.assertEqual(db.sales_boost('restaurant', ['ChaoHo']), 10.0)
        self.assertEqual(db.sales_boost('teahouse', ['Cheshire']), 5.0)
        self.assertEqual(db.sales_boost('juu_eatery', ['Helena', 'Eugen']), 20.0)
        self.assertEqual(db.sales_boost('restaurant', ['WorkerJuu']), 0.0)

    def test_cn_name(self):
        db = EconomyDatabase()
        self.assertEqual(db.cn_name('tofu_combo'), '经典豆腐套餐')
        self.assertEqual(db.cn_name('unknown_thing'), 'unknown_thing')


WINTER_DISHES = (
    'shiitake_chicken_soup',
    'green_jujube_porridge',
    'water_chestnut_cake',
    'sugar_tangerine_daifuku',
)
WINTER_GATHERED = (
    'winter_shiitake',
    'water_chestnut',
    'green_jujube',
    'sugar_tangerine',
)


class TestWinterEconomyData(unittest.TestCase):
    """冬季菜并入经济表后的售价/利润/季节/货架口径（Add by MHY）。"""

    def test_winter_dishes_are_merged_from_recipe_table(self):
        """经济表不另抄材料/时间，四道菜直接复用配方推导结果。"""
        for name in WINTER_DISHES:
            with self.subTest(dish=name):
                info = ECONOMY_PRODUCTS[name]
                self.assertEqual(
                    {k: info[k] for k in ('shop', 'time_min', 'materials')},
                    WINTER_MEAL_RECIPES[name])
                self.assertEqual(info['seasonal'], '冬季特产')
                self.assertEqual(set(info), set(ECONOMY_PRODUCTS['tofu']))

    def test_winter_dish_costs_and_prices_match_measurement(self):
        """2026-12 补测：成本/售价/利润落两位小数，利润仍等于 price - cost。"""
        expected = {
            'shiitake_chicken_soup': (5.0, 800.0, 795.0),
            'green_jujube_porridge': (64.44, 120.0, 55.56),
            'water_chestnut_cake': (0.0, 600.0, 600.0),
            'sugar_tangerine_daifuku': (180.0, 320.0, 140.0),
        }
        for name, (cost, price, profit) in expected.items():
            with self.subTest(dish=name):
                info = ECONOMY_PRODUCTS[name]
                self.assertEqual((info['cost'], info['price'], info['profit']),
                                 (cost, price, profit))
                self.assertEqual(info['profit'], round(info['price'] - info['cost'], 2))

    def test_seafood_rice_and_salad_costs_match_measurement(self):
        """回归：海鲜饭成本 296.10 → 146.10；蔬菜沙拉 36.68 → 38.89。"""
        seafood = ECONOMY_PRODUCTS['seafood_rice']
        self.assertEqual((seafood['cost'], seafood['price'], seafood['profit']),
                         (146.1, 900.0, 753.9))
        salad = ECONOMY_PRODUCTS['salad']
        self.assertEqual((salad['cost'], salad['price'], salad['profit']),
                         (38.89, 105.0, 66.11))

    def test_winter_dishes_are_filtered_to_winter_only(self):
        """冬菜只在冬季保留；换季时与常驻菜一样被过滤，不会混进其它季节。"""
        db = EconomyDatabase()
        names = list(WINTER_DISHES) + ['tofu']
        for season in ('spring', 'summer', 'autumn'):
            with self.subTest(season=season):
                self.assertEqual(db.filter_products(names, season=season), ['tofu'])
        self.assertEqual(db.filter_products(names, season='winter'), names)
        self.assertEqual(db.filter_products(names, season='none'), ['tofu'])

    def test_winter_dishes_are_not_recommended_off_season(self):
        db = EconomyDatabase()
        for season in ('spring', 'summer', 'autumn', 'none'):
            with self.subTest(season=season):
                names = {p['name'] for p in db.recommend_products('juu_eatery',
                                                                  season=season, top=50)}
                self.assertEqual(names & set(WINTER_DISHES), set())
        winter = {p['name'] for p in db.recommend_products('juu_eatery',
                                                           season='winter', top=50)}
        self.assertEqual({'water_chestnut_cake', 'sugar_tangerine_daifuku'} & winter,
                         {'water_chestnut_cake', 'sugar_tangerine_daifuku'})

    def test_winter_shelf_rank_uses_single_item_profit(self):
        """货架排序读单件利润：冬菇炖鸡 795 > 马蹄糕 600 > 大福 140 > 青枣粥 55.56。"""
        def shelf_rank(name):
            return 0, -ECONOMY_PRODUCTS[name]['profit']

        self.assertEqual(sorted(WINTER_DISHES, key=shelf_rank), [
            'shiitake_chicken_soup', 'water_chestnut_cake',
            'sugar_tangerine_daifuku', 'green_jujube_porridge',
        ])

    def test_winter_gathered_materials_are_terminal_base_inputs(self):
        """冬菇/马蹄/青枣/砂糖橘是有限采集或果园投入，不再递归展开成商品。"""
        db = EconomyDatabase()
        self.assertEqual(db.expand_materials('shiitake_chicken_soup'),
                         {'winter_shiitake': 2, 'chicken': 1})
        for material in WINTER_GATHERED:
            self.assertIn(material, BASE_MATERIALS)
            self.assertNotIn(material, ECONOMY_PRODUCTS)


class TestWinterShelfRankConsumption(unittest.TestCase):
    """实际方案生成器：冬季按单件利润选冬菜，换季时不把冬菜排上货架。"""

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

    def test_winter_dishes_enter_shelf_only_in_winter(self):
        winter_restaurant = planner.plan_shop('restaurant', season='winter')
        autumn_restaurant = planner.plan_shop('restaurant', season='autumn')
        self.assertIn('shiitake_chicken_soup', winter_restaurant.shelf)
        self.assertNotIn('shiitake_chicken_soup', autumn_restaurant.shelf)

        winter_eatery = planner.plan_shop('juu_eatery', season='winter')
        autumn_eatery = planner.plan_shop('juu_eatery', season='autumn')
        self.assertIn('water_chestnut_cake', winter_eatery.shelf)
        self.assertNotIn('water_chestnut_cake', autumn_eatery.shelf)

