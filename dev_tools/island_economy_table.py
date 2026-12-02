"""导出岛屿经济库全表（Markdown），便于查阅生产时间/成本/售价/利润。

用法（输出路径可选，默认 docs/island_economy_table.md）:
    uv run python -m dev_tools.island_economy_table [输出路径]
    uv run python dev_tools/island_economy_table.py [输出路径]

单向导出：读 module/island/island_economy.py（含冬季菜合并）的表写 Markdown，不回写代码表。
docs/ 被 .gitignore 忽略，产物不入库；数值仍手工维护，改完跑 validate_economy() 自检。
"""
import sys
from pathlib import Path

sys.path.insert(0, '.')
from module.island.island_economy import ECONOMY_PRODUCTS, SHOP_CN_NAMES, SHOP_LEVELS

SHOP_ORDER = ['restaurant', 'teahouse', 'juu_eatery', 'grill', 'juu_coffee']


def _num(value):
    """表格金额：整数不带小数点，非整数保留最多两位，避免把 146.10 截成 146。"""
    return f'{value:.2f}'.rstrip('0').rstrip('.')

lines = ['# 岛屿商品经济表（生产时间 / 成本 / 售价 / 利润）', '',
         '数据来源：碧蓝航线 wiki「岛屿计划」与仓库代码资源核对；冬季菜的材料/时间由游戏配方表推导，'
         '成本为补测材料费，售价取物品表 order_price。',
         '利润 = 售价 - 成本；不乘店铺等级系数（该系数不是售价倍率，也不参与货架利润排序）。'
         '效率 = 利润 除以 生产时间。',
         '自产材料 = 该原料本身也是岛屿商品（会占用同类产能）；基础材料（面粉/牛奶等）未展开。'
         '冬菇/马蹄为每日采集、青枣/砂糖橘为果园产出，供应受季节与槽位限制，成本是投入折算，不代表无限库存；'
         '马蹄糕成本为 0 只表示不另计金币材料费，不代表马蹄可以无限获取。', '']

for shop in SHOP_ORDER:
    items = [(k, v) for k, v in ECONOMY_PRODUCTS.items() if v['shop'] == shop]
    items.sort(key=lambda kv: -(kv[1]['profit'] / kv[1]['time_min'] if kv[1]['time_min'] else 0))
    lines.append('## ' + SHOP_CN_NAMES.get(shop, shop) + '（' + shop + '，' + str(len(items)) + ' 项）')
    lines.append('')
    lines.append('| 商品 | 英文名 | 生产时间 | 成本 | 售价 | 利润 | 效率/分 | 自产材料 | 季节 |')
    lines.append('| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |')
    for name, info in items:
        ppm = info['profit'] / info['time_min'] if info['time_min'] else 0
        subs = [ECONOMY_PRODUCTS[m]['cn_name'] for m in info['materials'] if m in ECONOMY_PRODUCTS]
        base = [m for m in info['materials'] if m not in ECONOMY_PRODUCTS]
        parts = '、'.join(subs + [m + '(基础)' for m in base]) or '—'
        lines.append('| ' + info['cn_name'] + ' | `' + name + '` | ' + str(info['time_min']) + ' 分 | '
                     + _num(info['cost']) + ' | ' + _num(info['price']) + ' | '
                     + _num(info['profit']) + ' | ' + ('%.1f' % ppm) + ' | ' + parts + ' | '
                     + (info['seasonal'] or '常驻') + ' |')
    lines.append('')

lines.append('## 店铺等级参数')
lines.append('')
lines.append('| 等级 | 货架格数 | 每格堆叠 | 售出系数（旧口径） | 满级容量 |')
lines.append('| --- | ---: | ---: | ---: | ---: |')
for level, cfg in SHOP_LEVELS.items():
    lines.append('| ' + level + ' | ' + str(cfg['slots']) + ' | ' + str(cfg['per_slot']) + ' | '
                 + str(cfg['sell_rate']) + ' | ' + str(cfg['slots'] * cfg['per_slot']) + ' |')
lines.append('')
lines.append('售出系数说明：这是店铺等级的售出/销量系数，不是售价倍率；旧版曾按 '
             'per_slot x 系数 / 1.6 估算每格销量，会把 6 件算成 5 件、货架永远填不满，现已废弃。'
             '实际售价与单件利润仍取商品表的 price/profit，货架排序按单件利润。')

# Modify by MHY, 输出路径改为真正取 argv（原实现写死 docs/，docstring 却声称支持 argv）
out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('docs/island_economy_table.md')
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text('\n'.join(lines) + '\n', encoding='utf-8')
print('已写入', out, '商品总数:', len(ECONOMY_PRODUCTS))