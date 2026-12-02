"""岛屿计划总览：一次性「刷新生产/上架方案」开关（Add by MHY，独立模块）。

WebUI 岛屿计划 → 全局配置里勾选「刷新生产/上架方案」后，下一次任意岛屿任务
启动时会执行一次：

    1.（可选）从最近日志刷新「已验证可生产」白名单
    2. 按经济库重新生成生产清单 + 上架清单
    3. 通过 config.cross_set_many 写回配置（走 ALAS 自己的保存事务）
    4. 开关自动复位（一次性，不会每次任务都刷）

写配置用 config 对象而不是直接改文件，避免与调度器的保存互相覆盖。
"""
from module.island.island_economy import SHOP_CN_NAMES
from module.island.island_planner import (
    DEFAULT_POST_NUMBERS,
    SHELF_SLOTS,
    SHOP_TASKS,
    config_key_values,
    load_verified,
    plan_all,
    refresh_verified_from_logs,
    shop_post_number,
)
from module.island.island_season_plan_data import season_is_active, season_is_retired
from module.island.island_state import state_file
from module.logger import logger

REFRESH_KEY = 'IslandPlan.IslandPlan.RefreshPlan'
STABLE_19_KEY = 'IslandPlan.IslandPlan.ApplyStable19'
VERIFIED_KEY = 'IslandPlan.IslandPlan.PlanVerifiedOnly'
MINE_KEY = 'IslandPlan.IslandPlan.PlanMineVerified'
SHELF_KEY = 'IslandPlan.IslandPlan.PlanShelfSlots'
# 默认只为货架和任务备货；额外成品会占用岗位和生产清单槽位。
EXTRA_MEALS_KEY = 'IslandPlan.IslandPlan.PlanExtraMeals'
SEASON_KEY = 'IslandPlan.IslandPlan.Season'
# 店铺等级：货架格数的兜底来源（见 plan_shelf_slots）
LEVEL_KEY = 'IslandBusiness.IslandBusiness.ShopLevel'


PAGE_FILE = state_file('island_season_plan_page.json')
# 上次自动请求刷新时的赛季缺口快照（见 request_refresh_on_gap_change）
GAP_FILE = state_file('island_season_gap.json')
# 上次自动生成的上架清单，用于区分「用户手填」与「上次方案」（见 _manual_shelf）
GENERATED_FILE = state_file('island_plan_generated.json')


# 赛季任务物品的囤积余量（Add by MHY）：按任务提交数量生产，再多留这么多。
# 提交会把物品扣走，留一点免得刚达标就被别的菜谱消耗掉、又要反复补产。
# 真机实测不设余量时严重超产：蔬菜沙拉 102、苹果汁 317，而任务只需要 100 / 250。
SEASON_BUFFER = 20


def season_stockpile(progress=None):
    """
    从赛季进度算出各店还要生产到什么数量（排进基础需求用）。

    之前方案刷新从不传 stockpile，导致「只在赛季任务里需要、却不在货架也不在
    基础需求里」的物品永远生产不出来——真机实测胡萝卜厚蛋烧、拿铁、便携快餐
    一直是 0，赛季任务卡死。材料类（农田牧场产物）没有对应店铺，交给农田牧场，
    直接跳过。

    Modify by MHY, 进度改为仓库读数（见 island_season_progress），不再依赖赛季页
    OCR 与「已领取/done」标记：提交任务后仓库数量掉下去，缺口自然重新出现；
    要停止某项生产，把配置里该物品的需求数量改成 0 即可。progress 只应来自进行中
    赛季（current_progress 已过滤过季任务），过季物品不会在这里生成囤货目标。

    目标数量是「任务需求 + SEASON_BUFFER」：按需生产，不再让物品无限堆积。

    Args:
        progress: {物品: (当前数量, 需求数量)}，None 视为没有进度

    Returns:
        dict: {店铺: {物品: 目标数量}}，没有缺口时返回 {}
    """
    from module.island.island_economy import ECONOMY_PRODUCTS

    # Modify by MHY, 进度来自仓库读数（island_season_progress），不再读赛季页快照
    if progress is None:
        return {}
    stockpile = {}
    for item, (have, need) in progress.items():
        if item not in ECONOMY_PRODUCTS:
            continue
        shop = ECONOMY_PRODUCTS[item].get('shop')
        if not shop or not need or need + SEASON_BUFFER <= have:
            continue
        # 目标给的是总量：planner 按目标库存排产。多留 SEASON_BUFFER 份余量，
        # 刚好够提交一次又不至于堆在仓库里。
        stockpile.setdefault(shop, {})[item] = need + SEASON_BUFFER
    return stockpile


def load_generated():
    """读取上次自动生成的上架清单。"""
    import json
    try:
        with open(GENERATED_FILE, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_generated(plans):
    """记录本次自动生成的上架清单，供下次刷新区分自动方案与手动配置。"""
    import json
    import os
    data = {shop: list(plan.shelf) for shop, plan in plans.items()}
    directory = os.path.dirname(GENERATED_FILE)
    try:
        if directory and not os.path.exists(directory):
            os.makedirs(directory, exist_ok=True)
        with open(GENERATED_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
    except OSError:
        logger.warning('[岛屿-方案刷新] 上架清单落盘失败，下次可能误判为手动配置')


def _manual_shelf(config):
    """
    取出玩家真正手动填写的上架清单。

    Product1-5 正是上一次刷新自己写进去的键。不加区分的话，第二次刷新起会把
    「上次的自动方案」当成用户手动清单无条件置顶，货架从此再也换不了品
    （离线实测：带 manual_shelf 时 5 家店的 shelf 与线上完全一致，等于没刷）。
    因此只有当前值与上次自动生成值**不同**时，才认定为手动配置。

    Args:
        config: AzurLaneConfig 实例

    Returns:
        dict: {店铺: [商品]}
    """
    generated = load_generated()
    manual = {}
    for shop, (task, index, _) in SHOP_TASKS.items():
        current = []
        for i in range(1, SHELF_SLOTS + 1):
            value = config.cross_get(
                f'IslandBusiness.IslandBusinessShop{index}.Product{i}', default='None')
            if value and value != 'None':
                current.append(value)
        if not current:
            continue
        if current == list(generated.get(shop, [])):
            continue  # 与上次自动生成一致：仍是方案的产物，不该钉死
        manual[shop] = current
    return manual


def season_have(progress):
    """
    赛季进度里各物品的当前数量（供 planner 按「还差多少」估算产能）。

    不按目标总量估算：仓库已有 248/270 时，按从零做 270 估会被误判产能不足
    （真机：碳烤肉串就差 22 个却被估成 102 时，远超整店一天的岗位工时——按岗位数
    只有 1~2 个岗位 x 24 时）。

    Args:
        progress: {物品: (当前数量, 需求数量)}

    Returns:
        dict: {物品: 当前数量}
    """
    from module.island.island_season_progress import progress_values

    # Modify by MHY, 未读到的库存留空，交给规划器按缺失信息处理。
    return {item: have for item, entry in (progress or {}).items()
            if (have := progress_values(entry)[0]) is not None}


def current_progress(config, season):
    """
    读取当前赛季进度：{物品: [当前数量, 需求数量]}，读不到赛季时返回 None。

    Modify by MHY, 餐品清单来自代码赛季表，需求数量与已完成来自配置，当前数量来自最近一次
    仓库读数。已勾选「已完成」或需求为 0 的餐品不在其中，不参与排产、方案刷新与提醒。

    Add by MHY, 2026-11-10：只有进行中的赛季才有任务清单。过季赛季直接返回空进度，
    不读配置里的残留需求，也不产生缺口。

    Args:
        config: AzurLaneConfig 实例
        season: 赛季

    Returns:
        dict | None: {物品: [当前数量, 需求数量]}
    """
    from module.island.island_economy import ECONOMY_PRODUCTS
    from module.island.island_season_progress import build_progress, load_have, read_slots

    if not season:
        return None
    if not season_is_active(season):
        return {}
    slots = read_slots(config, season, set(ECONOMY_PRODUCTS))
    return build_progress(slots, load_have())


def load_gap():
    """上次自动请求刷新时记录的赛季缺口与已提交集合。"""
    import json
    try:
        with open(GAP_FILE, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return set(), set()
    return set(data.get('gap') or ()), set(data.get('done') or ())


def save_gap(gap, done):
    """记录本次快照。"""
    import json
    import os
    try:
        directory = os.path.dirname(GAP_FILE)
        if directory and not os.path.exists(directory):
            os.makedirs(directory, exist_ok=True)
        with open(GAP_FILE, 'w', encoding='utf-8') as f:
            json.dump({'gap': sorted(gap), 'done': sorted(done)}, f,
                      ensure_ascii=False, indent=1)
    except OSError:
        logger.warning('[岛屿-方案刷新] 赛季缺口快照保存失败')


def flatten_gap(stockpile):
    """{店铺: {物品: 数量}} -> {'店铺/物品'} 集合，便于比对。"""
    return {f'{shop}/{item}' for shop, items in (stockpile or {}).items()
            for item in items}


def season_done(config, season):
    """
    本赛季已勾选「已完成」的物品集合。

    Add by MHY：current_progress() 已经把 done 项过滤掉了，判断「勾选完成后要不要刷新
    方案」必须另取一份完整 slots 状态（island_season_progress.read_slots）。

    Args:
        config: AzurLaneConfig 实例
        season: 赛季

    Returns:
        set[str]: 已完成的物品英文名
    """
    from module.island.island_economy import ECONOMY_PRODUCTS
    from module.island.island_season_progress import read_slots

    if not season:
        return set()
    # Add by MHY, 2026-11-10：过季任务已不参与排产，不再把旧 Done_ 当成变化依据
    if not season_is_active(season):
        return set()
    slots = read_slots(config, season, set(ECONOMY_PRODUCTS))
    return {s['item'] for s in slots if s['done']}


def plan_shelf_slots(config):
    """
    方案上架格数：配置有值照用，没配时按店铺等级的格数（钻石 4 格）。

    Add by MHY：原来缺省写死 5，绕过了钻石店的 4 格（island_economy.SHOP_LEVELS
    diamond slots=4），方案按 5 格排产、多出来的那格游戏直接忽略。

    Args:
        config: AzurLaneConfig 实例

    Returns:
        int: 上架格数
    """
    from module.island.island_economy import SHOP_LEVELS

    raw = config.cross_get(SHELF_KEY, default=None)
    if raw:
        try:
            return int(raw)
        except (TypeError, ValueError):
            logger.warning(f'[岛屿-方案刷新] PlanShelfSlots={raw!r} 非法，改按店铺等级取格数')
    level = config.cross_get(LEVEL_KEY, default=None)
    slots = SHOP_LEVELS.get(level, SHOP_LEVELS['diamond']).get('slots')
    return int(slots or SHOP_LEVELS['diamond']['slots'])


def shop_post_numbers(config):
    """
    各店实际岗位数（配置 <Task>.<Task>.PostNumber）。

    Add by MHY：方案产能原来写死「每店 2 岗 x 24 时」，从不读配置；真机五家店的
    PostNumber 都是 2，而代码默认值是 2/2/1/1/2，两边对不上。

    Args:
        config: AzurLaneConfig 实例

    Returns:
        dict: {店铺标识: 岗位数}
    """
    numbers = {}
    for shop, (task, _, _) in SHOP_TASKS.items():
        raw = config.cross_get(f'{task}.{task}.PostNumber',
                               default=DEFAULT_POST_NUMBERS.get(shop, 2))
        numbers[shop] = shop_post_number(shop, raw)
    return numbers


def request_refresh_on_gap_change(config, season):
    """
    赛季缺口出现新项、或「已完成」勾选变化时自动请求一次方案刷新（Add by MHY）。

    货架方案是一次性快照：物品进囤积时会被从货架剔除（摆上货架就会被顾客买走，
    赛季任务就凑不齐）——必须重新生成方案才会生效。靠手勾「刷新生产/上架方案」
    容易忘，所以这里比对快照自动触发。

    触发条件（Modify by MHY，两条并列）：
      - 出现新缺口：要把该物品从货架挪进囤积；
      - 「已完成」集合与快照不同：勾上某项后它从缺口集合里消失，是**子集**变化，
        旧判据「gap - old_gap 非空」看不见，过期囤积会永远留在生产清单里占产能
        （真机：蔬菜沙拉 x120、苹果汁 x270、拿铁 x120、汉堡肉饭 x70 占掉 43%~78%）。
        取消勾选同样触发，好把该物品放回货架。

    「攒够目标 / 缺口收窄」不触发：那时物品正停在囤积里、既不上架也不被买走，刷新
    反而会把它推回货架，被买空后又变成缺口，来回翻。你提交任务后仓库数量掉下去，
    缺口会重新出现，这时同样走「新缺口」触发，不再需要「已提交」标记。

    旧版快照里 done 恒为空（save_gap 第二个参数一直传 set()）；若你已经勾过「已完成」，
    升级后第一次比对必然不同、会多触发一次刷新——可接受，正好把过期囤积清出生产清单。

    Add by MHY, 2026-11-10：过季或未启用的赛季没有可排产的任务，直接返回，不写快照、
    不设置刷新开关。否则旧快照里残留的秋季缺口会在换季/降级后触发一次空任务刷新，
    把用户手填的营业方案覆盖成空 stockpile 的默认方案。

    Args:
        config: AzurLaneConfig 实例
        season: 赛季

    Returns:
        bool: 是否请求了刷新
    """
    if not season_is_active(season):
        return False
    gap = flatten_gap(season_stockpile(current_progress(config, season)))
    done = season_done(config, season)
    old_gap, old_done = load_gap()
    if gap == old_gap and done == old_done:
        return False
    save_gap(gap, done)
    if not (gap - old_gap) and done == old_done:
        # 只是有物品攒够了（缺口收窄）：让它留在囤积里，不动方案
        return False
    config.cross_set(REFRESH_KEY, True)
    try:
        config.update()
    except Exception:
        logger.exception('[岛屿-方案刷新] 自动刷新请求保存失败')
        return False
    return True


def _apply_stable_19(config):
    # Add by MHY, 两个请求同时到达时以用户选的固定菜单为准，普通刷新不留到下一轮。
    changes = {STABLE_19_KEY: False}
    if config.cross_get(REFRESH_KEY, default=False):
        changes[REFRESH_KEY] = False
    try:
        from module.island.island_stable_plan import stable_19_plan

        if config.cross_get(VERIFIED_KEY, default=True) and config.cross_get(MINE_KEY, default=True):
            refresh_verified_from_logs()
        plans = stable_19_plan(config)
        changes.update(config_key_values(plans))
    except ValueError as exc:
        logger.warning(f'[岛屿-19格排班] 保留原菜单：{exc}')
        applied = False
    except Exception:
        logger.exception('[岛屿-19格排班] 生成失败，保留原菜单')
        applied = False
    else:
        applied = True

    config.cross_set_many(changes)
    if applied:
        save_generated(plans)
        logger.info('[岛屿-19格排班] 已应用五店生产目标与上架菜单；未改动店员、岗位或分批设置')
        for plan in plans.values():
            logger.info(f"[岛屿-19格排班] {plan.cn_name}: {'；'.join(plan.notes)}")
    return applied


def refresh_plan_if_requested(config):
    """
    总览开关勾选时刷新一次生产/上架方案。

    Args:
        config: AzurLaneConfig 实例

    Returns:
        bool: 是否执行了刷新
    """
    if config.cross_get(STABLE_19_KEY, default=False):
        return _apply_stable_19(config)
    if not config.cross_get(REFRESH_KEY, default=False):
        return False

    logger.hr('岛屿方案刷新', level=2)
    season = config.cross_get(SEASON_KEY, default=None)
    try:
        # Add by MHY, 2026-11-10：过季赛季没有任务缺口，一次性请求也保留现有营业方案。
        # 之前的秋季任务会在这里按默认需求生成 stockpile，写回后又被常驻餐品轮换选中。
        if season_is_retired(season):
            logger.info(f'[岛屿-方案刷新] 赛季 {season} 的任务已过季，保留现有生产/上架方案')
            return False
        # Modify by MHY, 冬季任务由运行时独立叠加，刷新不重选营业货架或改写原槽位。
        if season == 'winter':
            logger.info('[岛屿-方案刷新] 冬季任务在后厨按营业储备与剩余工时动态排产，保留现有配置')
            return False
        # Modify by MHY, 赛季进度取自仓库读数（island_season_progress），不再读赛季页
        progress = current_progress(config, season)
        stockpile = season_stockpile(progress)
        # 产能估算按「还差多少」，不是按目标总量
        stock_have = season_have(progress)
        verified_only = bool(config.cross_get(VERIFIED_KEY, default=True))
        extra_meals = bool(config.cross_get(EXTRA_MEALS_KEY, default=False))
        shelf_slots = plan_shelf_slots(config)
        post_numbers = shop_post_numbers(config)
        if config.cross_get(MINE_KEY, default=True):
            counts = refresh_verified_from_logs()
            logger.info(f"[岛屿-方案刷新] 已验证可生产白名单已更新: {counts}")
        if verified_only:
            # 某店没有白名单条目时 plan_all 会整个跳过可生产过滤（fail-open）。
            # 这道闸门本是防「未解锁商品选品失败 -> GameStuckError -> 重启游戏」，
            # 静默失效代价很高，所以显式告警。
            verified = load_verified()
            missing = [SHOP_CN_NAMES.get(s, s) for s in SHOP_TASKS if not verified.get(s)]
            if missing:
                logger.warning(f"[岛屿-方案刷新] 以下店铺没有已验证名单，本次不做可生产"
                               f"过滤（未解锁商品可能触发选品失败重启）: {missing}")

        # 玩家手动配置的上架清单优先保留（例如照抄社区方案），其余格位由方案补
        manual_shelf = _manual_shelf(config)
        if manual_shelf:
            logger.info(f"[岛屿-方案刷新] 保留手动上架: "
                        f"{ {SHOP_CN_NAMES.get(k, k): v for k, v in manual_shelf.items()} }")

        if stockpile:
            logger.info(f"[岛屿-方案刷新] 赛季缺口排产: "
                        f"{ {SHOP_CN_NAMES.get(k, k): v for k, v in stockpile.items()} }")
        plans = plan_all(season=season, shelf_slots=shelf_slots,
                         verified_only=verified_only, manual_shelf=manual_shelf,
                         stockpile=stockpile, stock_have=stock_have,
                         post_numbers=post_numbers, extra_meals=extra_meals)
        values = config_key_values(plans)
        config.cross_set_many(values)
        save_generated(plans)
        logger.info(f"[岛屿-方案刷新] 已写入 {len(values)} 项配置（季节 {season}，"
                    f"只排已验证商品 {verified_only}，额外餐品排产 {extra_meals}）")
        for shop, plan in plans.items():
            meals = '、'.join(f'{n}x{q}' for n, q in plan.meals) or '（空）'
            logger.info(f"[岛屿-方案刷新] {plan.cn_name}: 生产 {meals}；"
                        f"上架 {plan.shelf or '（空）'}；"
                        f"产能 {plan.minutes / 60:.2f} 时 / "
                        f"{plan.capacity_hours:.1f} 时（{plan.post_number} 岗位）")
    except Exception:
        logger.exception("[岛屿-方案刷新] 刷新失败，本次跳过")
    finally:
        # 一次性开关：无论成败都复位，避免每次岛屿任务重复刷新
        config.cross_set(REFRESH_KEY, False)
        try:
            config.update()
        except Exception:
            logger.exception("[岛屿-方案刷新] 配置保存失败")
    return True
