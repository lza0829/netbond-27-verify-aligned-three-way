"""夹具 02：改会话状态后投影未刷（会话路夹具）。

只动 join_sessions 真源，不触发刷新；摘要卡片与册面现读同屏对照。
"""
from __future__ import annotations

from ..world import World, validate_evidence


def run() -> dict:
    w = World()
    ids = w.seed_basic()
    w.engine.refresh()

    # 真源：会话 开闸中 -> 握手失败（不经投影刷新）
    w.ledger.set_session_status(ids["sid"], "握手失败", "第2步人为失败")
    head = w.ledger.head()
    assert w.proj.is_lagging(head)

    cs_l = w.g_ledger.read_session(ids["sid"])
    cs_p = w.g_proj.read_session(ids["sid"])
    assert cs_l.answer == "握手失败"
    assert cs_p.answer == "握手中", "投影未刷应保持下发凭证后的旧态"
    assert cs_l.answer != cs_p.answer

    card_l = w.g_ledger.summary_card()
    card_p = w.g_proj.summary_card()
    # 开闸中/握手中计数：册面已无，投影仍有
    assert card_l["开闸中会话"] == 0
    assert card_p["开闸中会话"] == 1

    bundle = w.dual_bundle()
    assert not validate_evidence(bundle)
    # 同屏：摘要卡片与册面现读都在，且册面现读是真源值
    assert bundle["听册面臂"]["册面现读"]["会话"][0]["status"] == "握手失败"
    assert bundle["听投影臂"]["摘要卡片"]["开闸中会话"] == 1
    w.close()
    return {"夹具": "VPT-14-02 改会话态未刷", "结果": "通过", "断言数": 6,
            "听册面": cs_l.answer, "听投影": cs_p.answer, "bundle": bundle}
