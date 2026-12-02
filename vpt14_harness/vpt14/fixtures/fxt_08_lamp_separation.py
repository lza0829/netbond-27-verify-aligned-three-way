"""夹具 08：灯证权威拧花不得与核读投影拧花混账 + 全旁读走查。

两条题线分账：
- 灯证权威：在线灯被人工拨成与投影灯行不一致，只在「在线灯旁读」单列灯证拧花，
  不得改变会话/凭证的投影真源裁决；
- 核读投影：会话/凭证的两臂分叉仍由投影滞后独立产生、独立断言。
同时把摘要、配网闸、凭证匣、在线灯、握手轨、轮换口、回退痕旁读全部走到。
"""
from __future__ import annotations

from ..world import World, validate_evidence


def run() -> dict:
    w = World()
    ids = w.seed_basic()
    w.engine.refresh()

    # 握手轨旁读留真源行
    w.ledger.add_handshake(ids["sid"], "通过", "第一步")

    # d2 走完整链路入网：开闸 -> 下凭证 -> 握手三步 -> 收口亮灯
    d2 = ids["d2"]
    s2 = w.ledger.open_session(d2)
    c2 = w.ledger.issue_cred(d2, s2)
    for _ in range(3):
        w.ledger.add_handshake(s2, "通过")
    w.ledger.mark_online(d2)
    # 轮换发证（旧证即废）后刷新，让投影先与册面齐平
    new_c, old_c = w.ledger.rotate_cred(d2)
    assert old_c == c2
    r0 = w.engine.refresh()
    assert r0.result == "刷成功"

    # 1) 核读投影拧花：改新凭证态但不刷
    w.ledger.revoke_cred(new_c)
    # 2) 灯证拧花：人工拨灯与投影灯行相反（灯证权威另题）
    w.ledger.set_lamp(d2, "熄")

    bundle = w.dual_bundle()
    assert not validate_evidence(bundle)

    # 灯证旁读：能翻出灯证拧花，但它不进投影真源分叉断言
    lamp_rows = bundle["听册面臂"]["在线灯旁读"]
    d2_lamp = next(r for r in lamp_rows if r["device_id"] == d2)
    assert d2_lamp["lamp"] == "熄"
    assert d2_lamp["投影灯态"] == "亮", "投影未刷，投影灯行仍是亮"
    assert d2_lamp["灯证拧花"] is True

    # 投影真源分叉只包含凭证/会话，不含在线灯
    fork_subjects = " ".join(a["对象"] for a in bundle["真源分叉断言"])
    assert f"凭证{new_c}" in fork_subjects
    assert "在线" not in fork_subjects and "灯" not in fork_subjects, "灯证题不得混账进投影真源"

    # 全旁读非空走查
    assert bundle["听册面臂"]["握手轨旁读"], "握手轨旁读须走到"
    assert bundle["听册面臂"]["轮换口旁读"], "轮换口旁读须走到"
    assert bundle["听册面臂"]["配网闸旁读"], "配网闸旁读须走到"
    assert bundle["听册面臂"]["凭证匣旁读"], "凭证匣旁读须走到"
    assert bundle["听册面臂"]["回退痕旁读"] is not None

    # 两臂对凭证 new_c 的对外结论相反可核
    assert w.g_ledger.read_cred(new_c).answer == "已收回"
    assert w.g_proj.read_cred(new_c).answer == "有效"
    w.close()
    return {"夹具": "VPT-14-08 灯证权威分账+全旁读", "结果": "通过", "断言数": 9,
            "灯证旁读": d2_lamp, "bundle": bundle}
