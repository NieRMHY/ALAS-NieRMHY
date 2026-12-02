"""珍珠店 EN 入口资源（离线）。

Modify by MHY, 2026-12-02：EN 的「拜访好友」按钮比国服更宽、颜色更浅（216/216/216），
旧资源按国服区域与颜色加载，国际服点不到入口。
"""
import unittest

import numpy as np
from PIL import Image

import module.config.server as server
from module.base.button import Button
from module.base.utils import get_bbox

ASSET = 'assets/en/island_pearl_sell/ISLAND_PEARL_SHOP_FRIEND_ENTER.png'
CN_ASSET = 'assets/cn/island_pearl_sell/ISLAND_PEARL_SHOP_FRIEND_ENTER.png'


class PearlEnEntryTest(unittest.TestCase):
    def setUp(self):
        self._server = server.server
        # 先按当前服务器导入资源模块，避免首个导入发生在 EN 下、把模块级按钮锁到 EN
        from module.island_pearl_sell import assets as pearl_assets
        self._assets = pearl_assets
        server.server = 'en'

    def tearDown(self):
        server.server = self._server

    def test_generated_button_uses_the_en_asset(self):
        generated = self._assets.ISLAND_PEARL_SHOP_FRIEND_ENTER
        button = Button(area=generated.raw_area, color=generated.raw_color,
                        button=generated.raw_button, file=generated.raw_file, name='pearl_friend_enter')
        self.assertEqual(button.area, (804, 377, 1000, 411))
        self.assertTrue(button.file.endswith('/assets/en/island_pearl_sell/ISLAND_PEARL_SHOP_FRIEND_ENTER.png'))

    def test_en_asset_is_a_live_full_screen_crop(self):
        image = np.array(Image.open(ASSET).convert('RGB'))
        cn_image = np.array(Image.open(CN_ASSET).convert('RGB'))
        self.assertEqual(image.shape, (720, 1280, 3))
        # 资源必须是 1280x720 整屏图，button_extract 才能生成正确区域
        self.assertEqual(get_bbox(image), (804, 377, 1000, 411))
        self.assertFalse(np.array_equal(image, cn_image))

    def test_button_matches_its_own_crop(self):
        generated = self._assets.ISLAND_PEARL_SHOP_FRIEND_ENTER
        image = np.array(Image.open(ASSET).convert('RGB'))
        button = Button(area=generated.raw_area, color=generated.raw_color,
                        button=generated.raw_button, file=generated.raw_file)
        self.assertTrue(button.appear_on(image, threshold=10))


if __name__ == '__main__':
    unittest.main()
