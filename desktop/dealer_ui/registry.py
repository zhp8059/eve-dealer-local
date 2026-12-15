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
]
