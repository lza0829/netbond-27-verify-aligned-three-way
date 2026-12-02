"""夹具 03：改凭证状态后投影未刷（凭证路夹具，题目点名再交一份）。

只动 credentials 真源（有效 -> 已收回），不触发刷新；
凭证匣旁读、摘要卡片、册面现读同屏对照，两臂结论相反。
"""
from __future__ import annotations

from ..world import World, validate_evidence


def run() -> dict:
    w = World()
    ids = w.seed_basic()
    w.engine.refresh()

    fp_before = w.proj.fingerprint()
    w.ledger.revoke_cred(ids["cid"])           # 真源改凭证态
    fp_after = w.proj.fingerprint()
    assert fp_before == fp_after, "不刷投影时投影指纹必须不变"

    cc_l = w.g_ledger.read_cred(ids["cid"])
    cc_p = w.g_proj.read_cred(ids["cid"])
    assert cc_l.answer == "已收回"
    assert cc_p.answer == "有效", "投影未刷，凭证投影仍是有效"
    assert cc_l.answer != cc_p.answer

    card_l = w.g_ledger.summary_card()
    card_p = w.g_proj.summary_card()
    assert card_l["有效凭证"] == 0
    assert card_p["有效凭证"] == 1

    # 凭证匣旁读两臂对照
    box_l = w.g_ledger.side_cred_box()
    box_p = w.g_proj.side_cred_box()
    assert any(r["id"] == ids["cid"] and r["status"] == "已收回" for r in box_l)
    assert any(r["id"] == ids["cid"] and r["status"] == "有效" for r in box_p)

    bundle = w.dual_bundle()
    assert not validate_evidence(bundle)
    subjects = {a["对象"] for a in bundle["真源分叉断言"]}
    assert f"凭证{ids['cid']}" in subjects
    w.close()
    return {"夹具": "VPT-14-03 改凭证态未刷", "结果": "通过", "断言数": 7,
            "听册面": cc_l.answer, "听投影": cc_p.answer, "bundle": bundle}
