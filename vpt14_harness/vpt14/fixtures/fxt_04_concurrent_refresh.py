"""夹具 04：刷新与开闸并发半截。

刷新 pin 住册面快照后，交错回调里再开一个闸（册面前进）；
pin 快照不被污染，回执标 drift=True，投影按 pin 对齐并显式标注仍滞后。
"""
from __future__ import annotations

from ..world import World, validate_evidence


def run() -> dict:
    w = World()
    ids = w.seed_basic()
    w.engine.refresh()

    # 先制造一点待刷差异：关闸会话
    w.ledger.set_session_status(ids["sid"], "已关闸", "并发夹具预置差异")
    head_before = w.ledger.head()

    # 并发交错：刷新 pin 之后、重算之前，对另一设备开闸
    def interleave():
        w.ledger.open_session(ids["d2"])

    receipt = w.engine.refresh(interleave=interleave)
    assert receipt.result == "刷成功", receipt
    assert receipt.drift is True, "刷新期间册面前进，回执须标漂移"

    head_after = w.ledger.head()
    assert head_after > head_before
    # 投影对齐的是 pin 水位，不是最新水位 -> 仍滞后，核读廊须继续标滞后
    marker = w.proj.lag_marker(head_after)
    assert marker["滞后"] is True
    assert marker["册面水位"] == head_after
    assert marker["投影水位"] == receipt.pin_head

    # 再刷一次追平最新册面
    receipt2 = w.engine.refresh()
    assert receipt2.result == "刷成功"
    assert w.proj.is_lagging(w.ledger.head()) is False

    bundle = w.dual_bundle()
    assert not validate_evidence(bundle)
    assert bundle["听册面臂"]["刷新回执"][-2]["detail"].startswith("重算")
    w.close()
    return {"夹具": "VPT-14-04 刷新与开闸并发", "结果": "通过", "断言数": 6,
            "回执1": receipt.as_dict(), "回执2": receipt2.as_dict(),
            "滞后标": marker, "bundle": bundle}
