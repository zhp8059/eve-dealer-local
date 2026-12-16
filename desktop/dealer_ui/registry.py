"""已实现的「功能模块」窗口注册表。

主窗口工具栏的「功能模块」菜单和后续的模块扩展都以这里为准。
模块按需导入，避免启动时加载全部大窗口。
"""

MODULES = [
    {
        "key": "asset-wealth",
        "label": "资产财富",
        "module": "desktop.dealer_ui.wealth",
        "class": "AssetWealthWindow",
    },
    {
        "key": "refining",
        "label": "精炼配矿",
        "module": "desktop.dealer_ui.refining_appraisal",
        "class": "RefiningWindow",
    },
    {
        "key": "appraisal",
        "label": "物资估价",
        "module": "desktop.dealer_ui.refining_appraisal",
        "class": "AppraisalWindow",
    },
    {
        "key": "contracts",
        "label": "合同分析",
        "module": "desktop.dealer_ui.contracts",
        "class": "ContractWindow",
    },
    {
        "key": "lp-store",
        "label": "忠诚点价值",
        "module": "desktop.dealer_ui.lp_store",
        "class": "LPStoreWindow",
    },
    {
        "key": "planets",
        "label": "行星开发",
        "module": "desktop.dealer_ui.planets",
        "class": "PlanetWindow",
    },
    {
        "key": "product-analysis",
        "label": "商品分析",
        "module": "desktop.dealer_ui.product_analysis",
        "class": "ProductAnalysisWindow",
    },
    {
        "key": "character-profile",
        "label": "人物档案",
        "module": "desktop.dealer_ui.profiles",
        "class": "CharacterProfileWindow",
    },
    {
        "key": "corp-director",
        "label": "军团总监",
        "module": "desktop.dealer_ui.corp_director",
        "class": "CorpDirectorWindow",
    },
    {
        "key": "macro-economy",
        "label": "宏观经济",
        "module": "desktop.dealer_ui.macro",
        "class": "MacroWindow",
    },
    {
        "key": "custom-prices",
        "label": "自定义价格",
        "module": "desktop.dealer_ui.custom_prices",
        "class": "CustomPricesWindow",
    },
    {
        "key": "secretary",
        "label": "秘书商小助",
        "module": "desktop.dealer_ui.secretary",
        "class": "SecretaryWindow",
    },
    {
        "key": "blueprint-library",
        "label": "我的蓝图库",
        "module": "desktop.dealer_ui.blueprint_library",
        "class": "BlueprintLibraryWindow",
    },
]

MODULES.extend([
    dict(key="instances", label="蓝图实物明细", module="desktop.dealer_ui.holdings", **{"class":"Holdings"}),
    dict(key="locations", label="资产定位", module="desktop.dealer_ui.holdings", **{"class":"Assets"}),
])

MODULES.append({"key":"batch","label":"批量采购","module":"desktop.dealer_ui.batch","class":"Batch"})

MODULES.append({"key":"routes","label":"跨星域机会","module":"desktop.dealer_ui.routes","class":"Routes"})

MODULES.append({"key":"overview","label":"角色与军团总览","module":"desktop.dealer_ui.overview","class":"Overview"})

MODULES.append({"key":"maintenance","label":"备份与维护","module":"desktop.dealer_ui.maintenance","class":"Maintenance"})

MODULES.append({"key":"home","label":"首页概览","module":"desktop.dealer_ui.dashboard","class":"Dashboard"})
