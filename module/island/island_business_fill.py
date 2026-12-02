"""经营空货架补位（移植上游 #1511，按本分支的库存/赛季边界重写）。

上游按规划器的店铺 grade 取格数、按售价排序，并把所有仓库现货都当候补。
本分支：
  - 格数只认 IslandBusiness.ShopLevel；方案生成器的 PlanShelfSlots 不是游戏上限；
  - 候选只来自本轮库存校验读数，未知/过期不猜；
  - 只保护“候选本身”是储备菜/中间品，不因为成品用了某种原料就反向拦截成品
    （仓库里的成品被卖掉时不会再消耗它的原料）；
  - 复用 business_requirements / MEAL_RECIPES 计算货架、Meal 套餐和跨店原料。
"""
from module.island.island_economy import (
    BASE_MATERIALS,
    ECONOMY_PRODUCTS,
    SHOP_CN_NAMES,
    SHOP_LEVELS,
)
from module.island.island_season import SEASONAL_ITEMS
from module.island.island_season_progress import active_slots, read_slots
from module.island.island_winter_meals import MEAL_RECIPES, business_requirements
from module.logger import logger

SHOP_MODULES = {name: shop_type for shop_type, name in SHOP_CN_NAMES.items()}


def shelf_slots(config):
    """
    经营货架格数：只认 IslandBusiness.ShopLevel（铜/银 2、金 3、钻 4）。

    PlanShelfSlots 是方案生成器的排产格数，不是游戏实际货架上限；
    等级缺失或非法时返回 None，调用方据此放弃补位。
    """
    level = getattr(config, 'IslandBusiness_ShopLevel', None)
    if not level:
        return None
    info = SHOP_LEVELS.get(str(level).lower())
    slots = info.get('slots') if info else None
    return int(slots) if slots else None


def _expand(items, missing=None):
    """递归展开 MEAL_RECIPES 的套餐原料；missing 收集没有配方且不是基础材料的名字。"""
    result = set()
    pending = list(items)
    while pending:
        item = pending.pop()
        if item in result:
            continue
        result.add(item)
        info = MEAL_RECIPES.get(item)
        if info:
            pending.extend(info.get('materials', ()))
        elif missing is not None and item not in BASE_MATERIALS:
            missing.add(item)
    return result


def protected_items(config, shop_name, active_products, season):
    """
    空货架补位不能自动上架的餐品名，以及保留边界是否可确认。

    只保护候选“本身”是储备菜/中间品：
      - 该店所有季节限定餐品（含非当季）；
      - 当前赛季未完成任务餐品及其套餐原料（任务材料）；
      - business_requirements 里的货架/Meal 预留套餐及其原料（含跨店中间料）。
    成品用了某原料不代表它本身是储备，卖出成品不会再消耗原料，因此不反向拦截成品。

    Args:
        config: AzurLaneConfig 实例
        shop_name: 商店中文名
        active_products: 本店实际货架清单（含加成/库存/季节替换后的结果）
        season: 当前经营季节

    Returns:
        tuple[set[str], bool]: (受保护餐品名, 是否可安全补位)
    """
    protected = set()
    if not season:
        # 赛季未知时不猜 spring：直接跳过本轮补位，保留已选好的主菜单。
        return protected, False
    try:
        module_key = SHOP_MODULES.get(shop_name)
        if module_key:
            for items in SEASONAL_ITEMS.values():
                protected.update(items.get(module_key, ()))
        slots = read_slots(config, season, set(ECONOMY_PRODUCTS))
        active = [s['item'] for s in active_slots(slots)]
        missing = set()
        protected.update(_expand(active, missing))
        shelf = [p['name'] for p in active_products]
        protected.update(_expand(shelf, missing))
        if missing:
            logger.warning(f"[岛屿-经营] {shop_name}: 预留套餐原料未知，跳过本轮补位: {sorted(missing)}")
            return protected, False
        totals, unknown = business_requirements(config)
        if unknown:
            logger.warning(f"[岛屿-经营] {shop_name}: 营业储备未知，跳过本轮补位: {sorted(unknown)}")
            return protected, False
        protected.update(totals)
        return protected, True
    except Exception as e:
        # 坏 MealNumber、配方环等只影响本轮补位，不能弄丢已点的主菜单。
        logger.warning(f"[岛屿-经营] {shop_name}: 补位保护边界计算失败，跳过本轮补位: {e}")
        return protected, False
