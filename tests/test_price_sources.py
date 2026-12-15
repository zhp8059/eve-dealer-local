"""材料/成品分开定价的单元测试。"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import industry                                   # noqa: E402


class PriceSourceRoleTests(unittest.TestCase):
    def setUp(self):
        self.price = {"adjusted_price": 100, "average_price": 90}
        self.market = {"sell": 120, "buy": 80}

    def test_material_and_product_have_separate_sources(self):
        config = {
            "price_source": "adjusted",
            "material_price_source": "jita_sell",
            "product_price_source": "jita_buy",
        }
        material = industry.resolve_price(self.price, self.market, config, 34,
                                          role="material")
        product = industry.resolve_price(self.price, self.market, config, 34,
                                         role="product")
        self.assertEqual(material, (120.0, "吉他卖单"))
        self.assertEqual(product, (80.0, "吉他买单"))

    def test_blank_role_source_follows_primary_source(self):
        config = {
            "price_source": "adjusted",
            "material_price_source": "",
            "product_price_source": "",
        }
        self.assertEqual(
            industry.resolve_price(self.price, self.market, config, 34,
                                   role="material"),
            (100.0, "调整价"))
        self.assertEqual(
            industry.resolve_price(self.price, self.market, config, 34,
                                   role="product"),
            (100.0, "调整价"))

    def test_custom_price_overrides_role_source(self):
        config = {
            "price_source": "adjusted",
            "material_price_source": "jita_sell",
            "product_price_source": "jita_buy",
            "custom_prices": {"34": 55.5},
        }
        self.assertEqual(
            industry.resolve_price(self.price, self.market, config, 34,
                                   role="material"),
            (55.5, "自定义"))
        self.assertEqual(
            industry.resolve_price(self.price, self.market, config, 34,
                                   role="product"),
            (55.5, "自定义"))

    def test_role_source_falls_back_to_available_price(self):
        config = {
            "price_source": "adjusted",
            "material_price_source": "jita_sell",
            "product_price_source": "jita_sell",
        }
        material = industry.resolve_price(
            self.price, {"sell": 0, "buy": 0}, config, 34, role="material")
        self.assertEqual(material, (100.0, "调整价(兜底)"))


if __name__ == "__main__":
    unittest.main()
