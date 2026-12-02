"""岛屿稳定 19 格预设（纯计算）。

固定五家餐饮店的货架与生产清单，按当前账号的实际店员容量校验后，用运行端
的配方展开核对跨店原料和工时。只返回 ShopPlan，不写配置、不访问网络；任何
前提不满足都整单报错，避免把不完整的菜单写进配置。
"""
from module.island.island_economy import (
    CAPACITY_BOOST_CHARACTERS,
    ECONOMY_PRODUCTS,
    SHOP_CN_NAMES,
    SHOP_LEVELS,
)
from module.island.island_planner import (
    SHOP_TASKS,
    ShopPlan,
    code_products,
    config_key_values,
    load_unproducible,
    load_verified,
    production_requirements,
    shelf_options,
    shop_post_number,
)
from module.island.island_winter_meals import business_requirements

SHOP_LEVEL_KEY = 'IslandBusiness.IslandBusiness.ShopLevel'
SEASON_KEY = 'IslandPlan.IslandPlan.Season'
VERIFIED_KEY = 'IslandPlan.IslandPlan.PlanVerifiedOnly'
SHOP_LEVEL = 'diamond'
CAPACITY_RATIO = 0.9

# 固定货架：顺序即 Product1..N；同店递归原料不单独上架。
STABLE_SHELVES = {
    'restaurant': ('fo_tiao', 'tofu_combo', 'tofu_meat'),
    'teahouse': ('floral_fruity', 'lavender_tea', 'banana_mango', 'strawberry_lemon'),
    'juu_eatery': ('berry_orange', 'seafood_rice', 'orchard_duo', 'succulently_sweet'),
    'grill': ('double_energy', 'carnival', 'steak_bowl', 'stir_fried_chicken'),
    'juu_coffee': ('citrus_coffee', 'fruity_fruitier', 'morning_light', 'strawberry_milkshake'),
}
SHOP_ORDER = tuple(STABLE_SHELVES)

# 当前账号的每格容量基准：钻石 6 格 + 店员容量加成（有鱼/简餐无加成）。
BASELINE_PER_SLOT = {
    'restaurant': 6,
    'teahouse': 7,
    'juu_eatery': 6,
    'grill': 7,
    'juu_coffee': 7,
}


def stable_19_plan(config):
    """
    生成稳定 19 格预设。

    Args:
        config: AzurLaneConfig 实例，只读 cross_get 与店员/任务配置。

    Returns:
        dict: {店铺标识: ShopPlan}，可直接交给 config_key_values 写回。

    Raises:
        ValueError: 店铺等级、每格容量、岗位产能、解锁/白名单或运行端展开不符。
    """
    _require_diamond(config)
    per_slot = {shop: _configured_per_slot(config, shop) for shop in SHOP_ORDER}
    _require_baseline_capacity(per_slot)

    plans = _build_plans(config, per_slot)
    _attach_cross_shop(plans)
    expected = _expected_requirements(plans)
    runtime = _runtime_requirements(config, plans)
    _require_same_requirements(expected, runtime)
    _apply_minutes(plans, runtime)
    _require_post_capacity(plans)
    _require_implemented(plans)
    _require_available(config, expected)
    _annotate(plans, per_slot, expected)
    return plans


def _require_diamond(config):
    """店铺等级必须是钻石：货架格数与每格容量基准都按钻石店定义。"""
    level = str(config.cross_get(SHOP_LEVEL_KEY, default='diamond') or 'diamond').lower()
    if level == SHOP_LEVEL:
        return
    name = SHOP_LEVELS.get(level, {}).get('name', level)
    slots = SHOP_LEVELS[SHOP_LEVEL]['slots']
    raise ValueError(
        f'店铺等级为 {level}（{name}），稳定方案要求钻石店铺（{slots} 格货架）')


def _configured_per_slot(config, shop):
    """按运行端口径算本店每格容量：钻石基础值 + 店员容量加成。"""
    index = SHOP_TASKS[shop][1]
    staff = (
        config.cross_get(f'IslandBusiness.IslandBusinessShop{index}.Char1', default='None'),
        config.cross_get(f'IslandBusiness.IslandBusinessShop{index}.Char2', default='None'),
    )
    boosted = any(shop in CAPACITY_BOOST_CHARACTERS.get(char, ()) for char in staff)
    return int(SHOP_LEVELS[SHOP_LEVEL]['per_slot']) + int(boosted)


def _require_baseline_capacity(per_slot):
    """每格容量必须与当前账号的稳定基准一致；不一致说明店员被换过。"""
    issues = []
    for shop in SHOP_ORDER:
        actual = per_slot[shop]
        expected = BASELINE_PER_SLOT[shop]
        if actual == expected:
            continue
        index = SHOP_TASKS[shop][1]
        issues.append(
            f'{SHOP_CN_NAMES[shop]}实际每格容量 {actual}，稳定基准 {expected}'
            f'（请核对 IslandBusinessShop{index}.Char1/Char2 的容量加成，未改动店员）')
    if issues:
        _raise_gaps('稳定方案前提不满足', issues)


def _build_plans(config, per_slot):
    """先按固定货架建顶层清单；跨店中间品稍后追加。"""
    season = config.cross_get(SEASON_KEY, default=None)
    plans = {}
    for shop in SHOP_ORDER:
        task = SHOP_TASKS[shop][0]
        post_number = shop_post_number(
            shop, config.cross_get(f'{task}.{task}.PostNumber', default=None))
        plan = ShopPlan(shop, SHOP_LEVEL, season, post_number=post_number)
        plan.shelf = list(STABLE_SHELVES[shop])
        plan.meals = [(name, per_slot[shop]) for name in plan.shelf]
        plans[shop] = plan
    return plans


def _attach_cross_shop(plans):
    """把别店需要的原料追加到生产店，只加必要中间品，不重复计顶层。"""
    cross = {}
    for shop, plan in plans.items():
        _, requirements, _ = production_requirements(shop, plan.meals)
        for owner, items in requirements.items():
            if owner not in plans:
                raise ValueError(
                    f'稳定方案需要预设之外的店铺 {owner} 生产跨店原料，整单未写入')
            target = cross.setdefault(owner, {})
            for name, qty in items.items():
                target[name] = target.get(name, 0) + qty
    for owner, items in cross.items():
        plan = plans[owner]
        merged = dict(plan.meals)
        for name, qty in items.items():
            # 同名商品已是顶层时取较大库存下限；直售量由运行端另算，下面会校验。
            merged[name] = max(merged.get(name, 0), qty)
        plan.meals = list(merged.items())


def _expected_requirements(plans):
    """方案自身展开出的本店需求（顶层 + 店内递归原料 + 已追加的跨店中间品）。"""
    expected = {}
    for shop, plan in plans.items():
        own, _, _ = production_requirements(shop, plan.meals)
        expected[shop] = own
    return expected


def _runtime_requirements(config, plans):
    """用运行端的配方展开复核方案，返回按店铺分组的真实生产需求。"""
    values = config_key_values(plans)
    totals, unknown = business_requirements(_OverlayConfig(config, values))
    if unknown:
        names = '、'.join(SHOP_CN_NAMES.get(shop, shop) for shop in sorted(unknown))
        raise ValueError(f'运行端无法识别以下店铺的餐品配方：{names}，整单未写入')
    grouped = {shop: {} for shop in SHOP_ORDER}
    for name, qty in totals.items():
        info = ECONOMY_PRODUCTS.get(name)
        if info is None:
            raise ValueError(f'运行端展开了经济库没有的商品 {name}，整单未写入')
        shop = info['shop']
        if shop not in grouped:
            raise ValueError(f'运行端展开了预设之外的店铺商品 {shop}/{name}，整单未写入')
        grouped[shop][name] = qty
    return grouped


def _require_same_requirements(expected, runtime):
    """方案展开必须与运行端完全一致，否则写回后实际产量会偏离基线。"""
    issues = []
    for shop in SHOP_ORDER:
        if expected[shop] == runtime[shop]:
            continue
        names = sorted(set(expected[shop]) | set(runtime[shop]))
        detail = '、'.join(
            f'{_item_cn(name)} 方案{expected[shop].get(name, 0)}'
            f'/运行端{runtime[shop].get(name, 0)}'
            for name in names
            if expected[shop].get(name) != runtime[shop].get(name))
        issues.append(f'{SHOP_CN_NAMES[shop]}：{detail}')
    if issues:
        _raise_gaps('稳定方案与运行端配方展开不一致', issues)


def _apply_minutes(plans, runtime):
    """工时按运行端展开结果算：MealNumber 只是库存下限，不是生产上限。"""
    for shop, plan in plans.items():
        plan.minutes = sum(
            qty * float(ECONOMY_PRODUCTS[name]['time_min'])
            for name, qty in runtime[shop].items())


def _require_post_capacity(plans):
    """现有岗位必须承受自身工时（沿用规划器 90% 可用产能口径）。"""
    issues = []
    for shop in SHOP_ORDER:
        plan = plans[shop]
        usable = plan.capacity_hours * CAPACITY_RATIO * 60
        if plan.minutes > usable + 1e-6:
            issues.append(
                f'{plan.cn_name}：计划 {plan.minutes / 60:.2f} 时，'
                f'{plan.post_number} 个岗位可用 {usable / 60:.1f} 时'
                f'（{CAPACITY_RATIO:.0%}）')
    if issues:
        _raise_gaps('稳定方案超出岗位产能', issues)


def _require_implemented(plans):
    """商品必须既有生产按钮、又在经营配置可选值内。"""
    issues = []
    for shop in SHOP_ORDER:
        plan = plans[shop]
        producible = code_products(shop)
        options = set(shelf_options(shop))
        for name in plan.shelf:
            if name not in producible:
                issues.append(f'{_shop_item(shop, name)} 未在店铺代码中实现，不能排产')
            if name not in options:
                issues.append(f'{_shop_item(shop, name)} 不在经营配置可选值内，不能上架')
        for name, _ in plan.meals:
            if name not in producible:
                issues.append(f'{_shop_item(shop, name)} 未在店铺代码中实现，不能排产')
    if issues:
        _raise_gaps('稳定方案前提不满足', list(dict.fromkeys(issues)))


def _require_available(config, expected):
    """已知未解锁与 PlanVerifiedOnly 都要覆盖菜谱原料，缺一项就整单拒绝。"""
    verified_only = bool(config.cross_get(VERIFIED_KEY, default=True))
    verified = load_verified() if verified_only else {}
    unproducible = {shop: load_unproducible(shop) for shop in SHOP_ORDER}
    gaps = []
    for shop in SHOP_ORDER:
        items = expected[shop]
        allowed = verified.get(shop) if verified_only else None
        if verified_only and not allowed:
            detail = '、'.join(f'{_item_cn(name)}x{items[name]}' for name in sorted(items))
            gaps.append(f'{SHOP_CN_NAMES[shop]}没有已验证生产白名单，无法确认：{detail}')
            allowed = None
        for name in sorted(items):
            label = f'{_shop_item(shop, name)}x{items[name]}'
            if name in unproducible[shop]:
                gaps.append(f'{label} 在未解锁/不可生产名单内')
            elif allowed is not None and name not in allowed:
                gaps.append(f'{label} 不在已验证生产白名单')
    if gaps:
        _raise_gaps('稳定方案前提不满足', gaps)


def _annotate(plans, per_slot, expected):
    """把格数、工时口径和中间品写进报告，方便人工核对。"""
    for shop in SHOP_ORDER:
        plan = plans[shop]
        top = set(plan.shelf)
        units = sum(qty for name, qty in plan.meals if name in top)
        plan.notes.append(
            f'稳定预设货架 {len(plan.shelf)} 格 x {per_slot[shop]} 份 = {units} 份')
        plan.notes.append(
            f'运行端展开 {plan.minutes / 60:.2f} 时，'
            f'{plan.post_number} 岗位可用 {plan.capacity_hours * CAPACITY_RATIO:.1f} 时')
        plan.notes.append('MealNumber 是库存下限，工时按货架直售 + 菜谱耗用展开')
        cross = {name for name, _ in plan.meals} - top
        own = {name: qty for name, qty in expected[shop].items()
               if name not in top and name not in cross}
        if own:
            detail = '、'.join(
                f'{_item_cn(name)}x{qty}' for name, qty in sorted(own.items()))
            plan.notes.append(f'店内递归原料（不单独上架）: {detail}')
        if cross:
            detail = '、'.join(
                f'{_item_cn(name)}x{qty}' for name, qty in plan.meals if name in cross)
            plan.notes.append(f'跨店中间品（不上架）: {detail}')


class _OverlayConfig:
    """在只读配置上叠加方案值，供运行端函数展开；不写回。"""

    def __init__(self, config, values):
        self._config = config
        self._values = values

    def cross_get(self, key, default=None):
        if key in self._values:
            return self._values[key]
        return self._config.cross_get(key, default)


def _raise_gaps(title, gaps):
    """统一前提错误格式：标题 + 逐条具体缺口，调用方据此决定不写配置。"""
    raise ValueError(f'{title}，整单未写入：\n- ' + '\n- '.join(gaps))


def _item_cn(name):
    info = ECONOMY_PRODUCTS.get(name)
    return f'{info["cn_name"]}({name})' if info else name


def _shop_item(shop, name):
    return f'{SHOP_CN_NAMES[shop]}/{_item_cn(name)}'
