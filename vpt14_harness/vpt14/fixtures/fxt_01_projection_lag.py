"""夹具 01：投影滞后制造（先改册面，故意不刷投影）。

路径 A：投影滞后夹具制造。
断言：核读廊能标出滞后；听册面臂摘要跟册面、听投影臂摘要跟旧投影；
两臂对被改实体的对外结论相反可核。
"""
from __future__ import annotations

from ..world import World, validate_evidence


def run() -> dict:
    w = World()
    ids = w.seed_basic()
    # 先让投影与册面齐平一次
    r0 = w.engine.refresh()
    assert r0.result == "刷成功", r0

    # 人为制造不一致：改会话态 + 改凭证态，之后【故意不刷投影】
    w.ledger.set_session_status(ids["sid"], "已关闸", "夹具直改会话态")
    w.ledger.revoke_cred(ids["cid"])

    head = w.ledger.head()
    marker = w.proj.lag_marker(head)
    assert marker["滞后"] is True, "核读廊须能标出投影滞后"
    assert marker["落后量"] >= 1, marker

    # 两臂摘要各跟各的真源
    card_ledger = w.g_ledger.summary_card()
    card_proj = w.g_proj.summary_card()
    assert card_ledger["真源"] == "册面现读"
    assert card_proj["真源"] == "已落投影"
    assert card_ledger["开闸中会话"] == 0, "册面已关闸，听册面臂应读到0"
    assert card_proj["开闸中会话"] == 1, "投影未刷，听投影臂仍读旧值1"
    assert card_ledger["有效凭证"] == 0 and card_proj["有效凭证"] == 1

    # 同一实体两臂对外结论相反（投影初始会话态为「握手中」，下发凭证时推进）
    cs_l = w.g_ledger.read_session(ids["sid"])
    cs_p = w.g_proj.read_session(ids["sid"])
    assert cs_l.answer == "已关闸" and cs_p.answer == "握手中"
    assert cs_l.answer != cs_p.answer, "两臂对外结论须相反可核"
    cc_l = w.g_ledger.read_cred(ids["cid"])
    cc_p = w.g_proj.read_cred(ids["cid"])
    assert cc_l.answer == "已收回" and cc_p.answer == "有效"

    bundle = w.dual_bundle()
    problems = validate_evidence(bundle)
    assert not problems, problems
    # 分叉断言里必须能翻出这两个对象
    subjects = {a["对象"] for a in bundle["真源分叉断言"]}
    assert f"会话{ids['sid']}" in subjects and f"凭证{ids['cid']}" in subjects
    w.close()
    return {"夹具": "VPT-14-01 投影滞后制造", "结果": "通过", "断言数": 9,
            "滞后标": marker, "bundle": bundle}
