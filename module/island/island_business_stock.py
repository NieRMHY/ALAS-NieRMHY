"""经营端「上架前库存校验」独立模块（Add by MHY）。

背景：ALAS 原有逻辑只对**季节限定商品**做仓库库存校验；普通配置商品
（IslandBusinessShopN.Product1-5）在仓库没货时，上架会静默失败——那一格
空着，日志里还显示"选择餐品"，看不出来。

本模块在进入商店之前统一校验一次：
    进仓库截图 → OCR 本店全部商品库存 → 没货的换成「有货且利润更高」的候选

与经营主流程解耦：IslandBusiness 只需继承本 Mixin，并在批次开始前调用
_check_products_stock_for_batch()；替换逻辑 replace_missing_products()
是纯函数，可离线单测。
"""
import os

from module.base.template import Template
from module.island.island_away_cook import (
    load_defaults,
    resolve_away_cook,
    rotation_key,
    save_defaults,
    season_items_for_shop,
)
from module.island.island_economy import EconomyDatabase
from module.island.island_season import SeasonConfig
from module.island.island_economy import ECONOMY_PRODUCTS
from module.island.island_season_progress import read_slots, record_readings
from module.island.warehouse import WarehouseOCR
from module.logger import logger


class BusinessStockCheckMixin:
    """经营端库存校验（依赖宿主类提供 shop_products / active_products / 仓库导航）。"""

    STOCK_MIN = 1  # 低于该库存视为需要替换

    # ---------- 纯逻辑（可离线单测） ----------

    def rank_shop_products(self, shop_name):
        """
        本店可上架商品按利润/分钟降序（经济库缺失的商品排最后，保持原顺序）。

        Args:
            shop_name: 商店中文名

        Returns:
            list[str]
        """
        names = [p['name'] for p in self.shop_products.get(shop_name, [])]
        return EconomyDatabase().sort_by_profit(names)

    def record_stock_counts(self, shop_name, counts):
        """
        记录本轮库存校验的读数，供同轮空货架补位使用。

        只保存在实例上，不落盘、不跨任务复用；上一轮或旧快照不会成为候补依据。

        Args:
            shop_name: 商店中文名
            counts: {商品英文名: 仓库库存}，-1 表示未知
        """
        store = getattr(self, 'shop_stock_counts', None)
        if store is None:
            store = {}
            self.shop_stock_counts = store
        store[shop_name] = dict(counts)

    def clear_stock_counts(self, shop_name=None):
        """
        清空本轮库存读数缓存。

        Add by MHY：每次库存检查开始先清空，StockCheck 关闭或检查失败时也不能把
        上一轮/上一批次的读数留给空货架补位。

        Args:
            shop_name: 只清空该店；None 清空全部
        """
        if shop_name is None:
            self.shop_stock_counts = {}
            return
        store = getattr(self, 'shop_stock_counts', None)
        if store:
            store.pop(shop_name, None)

    def stocked_candidates(self, shop_name, exclude=()):
        """
        本店有现货的候选商品，按利润/分钟降序（沿用缺货替换的排序）。

        只认本轮 record_stock_counts 写入的读数：没有读数、未知（负数/None）
        或低于 STOCK_MIN 的商品都不作为候补，避免拿过期或没读到的库存猜。

        Args:
            shop_name: 商店中文名
            exclude: 不再重复上架的商品名集合

        Returns:
            list[dict]: 商品条目（含 name/button），按利润从高到低
        """
        store = getattr(self, 'shop_stock_counts', None)
        if not store:
            return []
        counts = store.get(shop_name)
        if not counts:
            return []
        exclude = set(exclude)
        candidates = []
        for name in self.rank_shop_products(shop_name):
            if name in exclude:
                continue
            try:
                stock = int(counts.get(name, -1))
            except (TypeError, ValueError, OverflowError):
                continue
            if stock < self.STOCK_MIN:
                continue
            product = self._find_product_by_name(shop_name, name)
            if product is not None:
                # 同名商品只占一个候补位，避免重复点击同一道菜
                exclude.add(name)
                candidates.append(product)
        return candidates

    def replace_missing_products(self, shop_name, counts, protected=()):
        """
        按库存数决定上架清单：没货的商品用有货的高利润候选替换。

        Args:
            shop_name: 商店中文名
            counts: {商品英文名: 仓库库存}
            protected: 只排除临时替补，不影响用户已经选中的商品

        Returns:
            tuple: (new_products, replacements)
                new_products: 替换后的商品条目列表（保持按钮对象）
                replacements: [(缺货商品, 替补商品, 替补库存)]
        """
        products = list(self.active_products.get(shop_name, []))
        if not products:
            return products, []

        ranked = self.rank_shop_products(shop_name)
        # 已在清单里的商品不再作为替补（同一商品占两格没有意义）
        reserved = {p['name'] for p in products}.union(protected)
        used = set()
        new_products = []
        replacements = []

        for item in products:
            name = item['name']
            # Modify by MHY, 缺失读数与模板未匹配都表示未知，避免误换货架。
            stock = counts.get(name, -1)
            if stock < 0:
                # 库存未知（没有仓库模板）：保守起见保持原配置
                new_products.append(item)
                used.add(name)
                continue
            if stock >= self.STOCK_MIN:
                new_products.append(item)
                used.add(name)
                continue
            candidate = None
            for cand in ranked:
                if cand in reserved or cand in used:
                    continue
                if counts.get(cand, 0) < self.STOCK_MIN:
                    continue
                found = self._find_product_by_name(shop_name, cand)
                if found is None:
                    continue
                candidate = (found, cand)
                break
            if candidate is None:
                logger.warning(f"[岛屿-库存校验] {shop_name} {name} 无库存且无可替换候选，保持原配置")
                new_products.append(item)
                used.add(name)
                continue
            found, cand = candidate
            new_products.append(found)
            used.add(cand)
            replacements.append((name, cand, counts[cand]))
        return new_products, replacements

    # ---------- 设备交互 ----------

    def _stock_check_template(self, shop_type, name):
        """
        商品 → 仓库识别模板。

        复用生产端的仓库小图；经营货架的商品图标样式不同，不用于读仓库。

        Args:
            shop_type: 店铺类型标识（restaurant/teahouse/...）
            name: 商品英文名

        Returns:
            Template 或 None（该商品没有仓库模板）
        """
        if (shop_type, name) == ('juu_coffee', 'cheese'):
            # Modify by MHY, 芝士是跨店中间品，后厨从岛屿公共素材读取它。
            from module.island.assets import TEMPLATE_CHEESE
            return TEMPLATE_CHEESE
        path = f'./assets/cn/island_{shop_type}/TEMPLATE_{name.upper()}.png'
        if not os.path.exists(path):
            return None
        return Template(file={'cn': path, 'en': path, 'jp': path, 'tw': path})

    def check_configured_products_stock(self, shop_name):
        """
        校验本店配置商品库存并替换缺货项。

        会离开经营页去仓库，调用方负责之后切回经营页签。

        Args:
            shop_name: 商店中文名

        Returns:
            int: 替换数量
        """
        # Add by MHY, 每次检查开始清空本店读数；失败/关闭时不会留下旧缓存。
        self.clear_stock_counts(shop_name)
        products = list(self.active_products.get(shop_name, []))
        # 菜单为空时，只有显式开启空货架补位才需要读仓库；否则保持原来的跳过行为。
        if not products and not getattr(self.config, 'IslandBusiness_FillEmptySlots', False):
            return 0
        shop_type = self.SHOP_SEASON_MAP.get(shop_name, '')
        if not shop_type:
            logger.warning(f"[岛屿-库存校验] 未知商店 {shop_name}，跳过")
            return 0

        logger.info(f"[岛屿-库存校验] {shop_name} 校验商品库存")
        # 与生产端一致：只按「来源」筛选（种类=成品+来源的交集会是空列表，导致全读 0）
        self.goto_warehouse_within_postmanage(shop_type, None)
        self.device.sleep(0.5)
        self.device.screenshot()

        # 自带 OCR 实例：经营类不强依赖 WarehouseOCR 基类，保持模块自持
        warehouse = WarehouseOCR()
        counts = {}
        for item in self.shop_products.get(shop_name, []):
            name = item['name']
            template = self._stock_check_template(shop_type, name)
            if template is None:
                counts[name] = -1  # 无仓库模板：库存未知，保持原配置
                continue
            # Modify by MHY, 单页未匹配或 OCR 失败不等于零库存。
            count = warehouse.ocr_item_quantity(self.device.image, template, strict=True)
            counts[name] = count if count is not None else -1

        logger.info(f"[岛屿-库存校验] {shop_name} 读取库存（-1 为未知）: {counts}")
        if not products:
            # 菜单为空：只需把本轮读数留给补位，不改动常驻餐品/货架配置。
            if not any(value >= 0 for value in counts.values()):
                logger.warning(f"[岛屿-库存校验] {shop_name} 未读到任何库存，跳过本次补位")
                return 0
            self.record_stock_counts(shop_name, counts)
            logger.info(f"[岛屿-库存校验] {shop_name} 未配置餐品，仅记录库存供空货架补位")
            return 0
        # Modify by MHY, 旧自动常驻菜的恢复依赖来源记录，与本次截图是否可读无关。
        try:
            self._rotate_away_cook(shop_type, counts)
        except Exception as e:
            logger.warning(f"[岛屿-常驻餐品] 轮换失败: {e}")

        if not any(value >= 0 for value in counts.values()):
            # 整页未知时保留原清单，保存现场以便核对筛选和模板。
            logger.warning(f"[岛屿-库存校验] {shop_name} 未读到任何库存，跳过本次校验")
            try:
                from PIL import Image
                path = os.path.join('log', f'island_stock_{shop_type}.png')
                Image.fromarray(self.device.image).save(path)
                logger.info(f"[岛屿-库存校验] 现场截图: {path}")
            except Exception:
                logger.warning("[岛屿-库存校验] 现场截图保存失败")
            return 0

        # Add by MHY, 空货架补位只使用本轮读数；落实例不落盘，避免下一轮复用过期库存。
        self.record_stock_counts(shop_name, counts)
        new_products, replacements = products, []
        if any(0 <= counts.get(p['name'], -1) < self.STOCK_MIN for p in products):
            # Modify by MHY, 缺货替补与空格补位同样会卖掉库存，不能动用别店的套餐原料。
            protected, ready = self._fill_protected_items(shop_name)
            if ready:
                new_products, replacements = self.replace_missing_products(shop_name, counts, protected)
        for missing, candidate, stock in replacements:
            logger.info(f"[岛屿-库存校验] {shop_name} {missing} 无库存，"
                        f"替换为 {candidate}（库存 {stock}）")
        if replacements:
            self.active_products[shop_name] = new_products
        # Modify by MHY, 无可替补与库存充足是不同结果，未知读数单独报告。
        missing = [p['name'] for p in new_products
                   if 0 <= counts.get(p['name'], -1) < self.STOCK_MIN]
        unknown = [p['name'] for p in new_products if counts.get(p['name'], -1) < 0]
        if missing:
            logger.warning(f"[岛屿-库存校验] {shop_name} 仍缺货且无替补: {missing}")
        if unknown:
            logger.warning(f"[岛屿-库存校验] {shop_name} 库存未知，保留配置待上架页核对: {unknown}")
        if not replacements and not missing and not unknown:
            logger.info(f"[岛屿-库存校验] {shop_name} 配置商品库存充足，无需替换")
        return len(replacements)

    def _rotate_away_cook(self, shop_type, counts):
        """
        按赛季任务缺口切换本店常驻餐品（Island<店>NextTask.AwayCook）。

        缺口只采用已确认的库存；未知读数不触发轮换。
        任务停用后，仅凭自动值记录恢复历史常驻菜。

        Args:
            shop_type: 店铺类型标识
            counts: {商品英文名: 仓库库存}
        """
        key = rotation_key(shop_type)
        if not key:
            return
        season = SeasonConfig(self.config).season
        # Modify by MHY, 冬季也核对历史自动值；恢复策略由来源记录决定。
        if not season:
            return

        # Modify by MHY, 需求数量与已完成来自配置：已勾选「已完成」的物品不再轮换成常驻餐品，
        # 空闲产能自动转去做下一个缺口最大的
        # Modify by MHY, 冬季只回收旧自动值，有限任务由后厨配额管理，绝不改成常驻菜。
        slots = [] if season == 'winter' else read_slots(self.config, season, set(ECONOMY_PRODUCTS))
        shop_items = season_items_for_shop(shop_type, season, slots)

        # Modify by MHY, 赛季物品同样使用严格读数，未知状态不产生生产缺口。
        season_counts = dict(counts)
        for item, _, _ in shop_items:
            if item in season_counts:
                continue
            template = self._stock_check_template(shop_type, item)
            if template is None:
                season_counts[item] = -1
                continue
            count = WarehouseOCR().ocr_item_quantity(self.device.image, template, strict=True)
            season_counts[item] = count if count is not None else -1

        # Modify by MHY, 只有有效库存覆盖进度，未知读数保留上次记录。
        readable = {item: season_counts[item] for item, _, _ in shop_items
                    if season_counts.get(item, -1) >= 0}
        record_readings(readable)

        progress = {item: f'{readable.get(item, "未知")}/{need}'
                    for item, need, _ in shop_items}
        if progress:
            logger.info(f"[岛屿-赛季任务] {shop_type} 进度: {progress}")
        if len(readable) < len(shop_items):
            # Modify by MHY, 未读到全部任务库存时，不按零补产，也不当成任务完成恢复。
            logger.warning(f"[岛屿-常驻餐品] {shop_type} 任务库存未知，本轮保持常驻菜")
            return

        current = self.config.cross_get(key, default='None')
        defaults = load_defaults()
        target, defaults = resolve_away_cook(
            shop_type, season, season_counts, current, defaults, slots=slots)
        if target != current:
            logger.info(f"[岛屿-常驻餐品] {shop_type}: {current} -> {target}"
                        f"（赛季 {season} 自动配置核对）")
            self.config.cross_set(key, target)
        save_defaults(defaults)
        if target != current:
            self.config.update()

    def _check_products_stock_for_batch(self, batch_shops):
        """
        对当前批次的商店逐个校验库存，结束后统一切回经营页签。

        Args:
            batch_shops: 批次商店列表（每项含 'name'）
        """
        # Add by MHY, 每批检查开始清空本轮读数；关闭 StockCheck 时也不复用旧缓存。
        self.clear_stock_counts()
        if not getattr(self.config, 'IslandBusiness_StockCheck', True):
            return
        for shop in batch_shops:
            # 异常隔离：附加模块出错只跳过本次校验，不能让经营任务挂掉
            # （未处理异常会触发游戏重启→重试→死循环）
            try:
                self.check_configured_products_stock(shop['name'])
            except Exception:
                self.clear_stock_counts(shop['name'])
                logger.exception(f"[岛屿-库存校验] {shop['name']} 校验异常，本店按原配置上架")
            # 仓库校验会离开经营页，重新导航回经营页签
            self.goto_postmanage()
            self._switch_to_business_tab()
            self._handle_food_review()
