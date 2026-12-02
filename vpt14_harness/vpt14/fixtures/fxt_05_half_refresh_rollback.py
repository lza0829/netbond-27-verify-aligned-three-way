"""夹具 05：半截刷新失败回滚。

在「摘要」步注入失败：前面的投影行已被物理写成半截脏投影，
引擎必须整体回滚到刷新前锚点——摘要回到刷新前、投影不留脏、
读侧回退痕留痕、在线灯旁读与回退痕旁读能同时翻出半截态。
随后穷举全部 8 个刷新步骤的失败注入；落盘证据束在穷举后截取，
覆盖全部回退痕与三态回执。
"""
from __future__ import annotations

from ..refresh import STEPS
from ..world import World, validate_evidence


def run() -> dict:
    w = World()
    ids = w.seed_basic()
    ok = w.engine.refresh()
    assert ok.result == "刷成功"

    # 制造待刷差异
    w.ledger.set_session_status(ids["sid"], "已关闸", "半截夹具预置")
    w.ledger.revoke_cred(ids["cid"])
    anchor_fp = w.proj.fingerprint()
    anchor_summary = w.proj.summary()
    anchor_meta = w.proj.meta()
    assert anchor_meta["refreshing"] == 0

    receipt = w.engine.refresh(fail_at="摘要")
    assert receipt.result == "半截回滚", receipt
    assert receipt.failed_step == "摘要"
    assert receipt.applied_head is None

    # 投影整体回到锚点：指纹一致、水位/版本不动、refreshing 已清
    assert w.proj.fingerprint() == anchor_fp, "半截回滚后投影指纹须与刷新前一致"
    meta = w.proj.meta()
    assert meta["refreshing"] == 0, "半截态标记必须清掉"
    assert meta["proj_version"] == anchor_meta["proj_version"], "版本不得前进"
    assert meta["ledger_head"] == anchor_meta["ledger_head"], "水位不得前进"

    # 摘要回到刷新前，不留脏投影
    assert w.proj.summary() == anchor_summary
    assert w.g_proj.read_session(ids["sid"]).answer == "握手中"
    assert w.g_proj.read_cred(ids["cid"]).answer == "有效"

    # 读侧回退痕留痕，且与真源回退痕分账
    trail = w.g_ledger.side_rollback_trail()
    assert len(trail["刷新回退痕"]) == 1
    rb = trail["刷新回退痕"][0]
    assert rb["failed_step"] == "摘要"
    assert rb["restored_proj_version"] == anchor_meta["proj_version"]

    # 再做一次无故障刷新，应能成功追平，证明回滚没把库弄坏
    again = w.engine.refresh()
    assert again.result == "刷成功"
    assert w.g_proj.read_session(ids["sid"]).answer == "已关闸"
    # 齐平后再刷：回执「册面未变」，三态在本夹具内集齐
    idle = w.engine.refresh()
    assert idle.result == "册面未变"

    # 穷举：每个刷新步骤注入失败，都必须回滚到各自刷新前锚点、不留脏投影
    for step in STEPS:
        # 再制造差异让刷新确有活干（每次都改会话态，水位继续前进）
        w.ledger.set_session_status(ids["sid"], "握手中", f"{step}步失败前置差异")
        fp = w.proj.fingerprint()
        sm = w.proj.summary()
        rr = w.engine.refresh(fail_at=step)
        assert rr.result == "半截回滚" and rr.failed_step == step, (step, rr)
        assert w.proj.fingerprint() == fp, f"{step}步失败后投影须回锚"
        assert w.proj.summary() == sm, f"{step}步失败后摘要不得留脏"
        assert w.proj.meta()["refreshing"] == 0
    # 全部步骤都验过后，读侧回退痕条数 = 摘要步1次 + 穷举8次
    trail_all = w.g_ledger.side_rollback_trail()["刷新回退痕"]
    assert len(trail_all) == 1 + len(STEPS)
    failed_steps = {x["failed_step"] for x in trail_all}
    assert failed_steps == set(STEPS), f"回退痕须覆盖全部步骤，实际 {failed_steps}"

    # 证据束在穷举后截取：在线灯旁读与回退痕旁读同屏，回执三态齐全
    bundle = w.dual_bundle()
    assert not validate_evidence(bundle)
    assert bundle["听册面臂"]["在线灯旁读"] is not None
    assert len(bundle["听册面臂"]["回退痕旁读"]["刷新回退痕"]) == 1 + len(STEPS)
    receipt_states = {x["result"] for x in bundle["听册面臂"]["刷新回执"]}
    assert receipt_states == {"刷成功", "册面未变", "半截回滚"}, receipt_states
    w.close()
    return {"夹具": "VPT-14-05 半截刷新回滚", "结果": "通过",
            "断言数": 11 + len(STEPS) * 4 + 4,
            "失败回执": receipt.as_dict(), "回退痕": rb, "bundle": bundle}
