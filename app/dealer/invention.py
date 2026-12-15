"""发明解码器数据。

数值来自官方 SDE 的 typeDogma 属性（经本地 SDE 核对）：
  1112 inventionPropabilityMultiplier  成功率倍率
  1113 inventionMEModifier             发明出的 BPC 的 ME 修正
  1114 inventionTEModifier             发明出的 BPC 的 TE 修正
  1124 inventionMaxRunModifier         发明出的 BPC 最大流程数修正

当前合同分析只用成功率倍率、流程数修正和解密器成本；ME/TE 修正留给蓝图
本身的显示与后续制造模拟使用。
"""

from __future__ import annotations


DECRYPTORS = (
    {"type_id": 34201, "name": "加速装置解码器", "name_en": "Accelerant Decryptor",
     "probability_multiplier": 1.2, "me_modifier": 2.0, "te_modifier": 10.0,
     "runs_modifier": 1},
    {"type_id": 34202, "name": "获取装置解码器", "name_en": "Attainment Decryptor",
     "probability_multiplier": 1.8, "me_modifier": -1.0, "te_modifier": 4.0,
     "runs_modifier": 4},
    {"type_id": 34203, "name": "放大装置解码器", "name_en": "Augmentation Decryptor",
     "probability_multiplier": 0.6, "me_modifier": -2.0, "te_modifier": 2.0,
     "runs_modifier": 9},
    {"type_id": 34204, "name": "等价装置解码器", "name_en": "Parity Decryptor",
     "probability_multiplier": 1.5, "me_modifier": 1.0, "te_modifier": -2.0,
     "runs_modifier": 3},
    {"type_id": 34205, "name": "处理装置解码器", "name_en": "Process Decryptor",
     "probability_multiplier": 1.1, "me_modifier": 3.0, "te_modifier": 6.0,
     "runs_modifier": 0},
    {"type_id": 34206, "name": "对称装置解码器", "name_en": "Symmetry Decryptor",
     "probability_multiplier": 1.0, "me_modifier": 1.0, "te_modifier": 8.0,
     "runs_modifier": 2},
    {"type_id": 34207, "name": "优化的获取装置解码器",
     "name_en": "Optimized Attainment Decryptor",
     "probability_multiplier": 1.9, "me_modifier": 1.0, "te_modifier": -2.0,
     "runs_modifier": 2},
    {"type_id": 34208, "name": "优化的放大装置解码器",
     "name_en": "Optimized Augmentation Decryptor",
     "probability_multiplier": 0.9, "me_modifier": 2.0, "te_modifier": 0.0,
     "runs_modifier": 7},
)

_BY_ID = {int(item["type_id"]): dict(item) for item in DECRYPTORS}


def decryptor_info(type_id):
    """返回指定解码器的数据；0/None/未知返回 None。"""
    try:
        tid = int(type_id or 0)
    except (TypeError, ValueError):
        return None
    item = _BY_ID.get(tid)
    return dict(item) if item else None


def decryptor_options(store=None):
    """给设置界面用的解码器列表（第一项永远是不使用）。"""
    names = {}
    if store is not None:
        try:
            names = store.type_names([item["type_id"] for item in DECRYPTORS])
        except Exception:
            names = {}
    out = [{"type_id": 0, "name": "不使用",
            "probability_multiplier": 1.0, "me_modifier": 0.0,
            "te_modifier": 0.0, "runs_modifier": 0}]
    for item in DECRYPTORS:
        row = dict(item)
        row["name"] = names.get(item["type_id"]) or item["name"]
        out.append(row)
    return out
