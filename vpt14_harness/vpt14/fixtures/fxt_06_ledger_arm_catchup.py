"""夹具 06：听册面臂——刷新后投影纠到册面（路径 B）。

人为不一致后，听册面臂的对外结论始终钉册面；执行一次成功刷新，
投影被纠偏追上册面现读，两臂结论重新收敛；刷新回执为「刷成功」。
"""
from __future__ import annotations

from ..world import World, validate_evidence


def run() -> dict:
    w = World()
    ids = w.seed_basic()
    w.engine.refresh()

    # 人为拧花：会话 + 凭证双改，不刷
    w.ledger.set_session_status(ids["sid"], "已入网", "握手满三步(夹具直改)")
    w.ledger.revoke_cred(ids["cid"])

    # 刷新前：听册面臂已钉新值，听投影臂仍是旧值
    assert w.g_ledger.read_session(ids["sid"]).answer == "已入网"
    assert w.g_proj.read_session(ids["sid"]).answer == "握手中"
    card_l_before = w.g_ledger.summary_card()
    card_p_before = w.g_proj.summary_card()
    assert card_l_before["有效凭证"] == 0 and card_p_before["有效凭证"] == 1

    # 听册面臂驱动刷新纠偏
    receipt = w.engine.refresh()
    assert receipt.result == "刷成功"
    assert receipt.applied_head == w.ledger.head()

    # 刷新后投影追上册面：两臂收敛
    assert w.g_proj.read_session(ids["sid"]).answer == "已入网"
    assert w.g_proj.read_cred(ids["cid"]).answer == "已收回"
    card_p_after = w.g_proj.summary_card()
    card_l_after = w.g_ledger.summary_card()
    assert card_p_after["有效凭证"] == card_l_after["有效凭证"] == 0
    assert card_p_after["开闸中会话"] == card_l_after["开闸中会话"]
    assert w.proj.is_lagging(w.ledger.head()) is False

    bundle = w.dual_bundle()
    assert not validate_evidence(bundle)
    # 收敛后分叉断言应为空（已无不一致对象）
    assert bundle["真源分叉断言"] == []
    w.close()
    return {"夹具": "VPT-14-06 听册面刷新纠投影", "结果": "通过", "断言数": 9,
            "回执": receipt.as_dict(), "bundle": bundle}
