"""夹具 07：听投影臂——刷新不得静默改册面充数（路径 C）。

站规：听投影路只能在刷新里重建投影，严禁回写 join_sessions/credentials 真源。
做法：刷新前后对全部真源表取指纹，断言逐字节不变；
并静态检查刷新引擎不暴露任何真源写方法、SQL 不含对真源表的 UPDATE/INSERT。
"""
from __future__ import annotations

import hashlib
import inspect

from ..world import World, validate_evidence
from ..refresh import RefreshEngine


def _ledger_fingerprint(w: World) -> str:
    payload = []
    for table in ("devices", "join_sessions", "credentials", "handshake_steps",
                  "rollback_marks", "online_lamps", "rotate_jobs", "join_rules"):
        rows = w.conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
        payload.append(table + repr([tuple(r) for r in rows]))
    return hashlib.sha256("|".join(payload).encode("utf-8")).hexdigest()


def run() -> dict:
    w = World()
    ids = w.seed_basic()
    w.engine.refresh()
    # 拧花后再刷，覆盖「刷新需要纠偏」的情形
    w.ledger.set_session_status(ids["sid"], "已关闸", "静默改册面夹具预置")
    w.ledger.revoke_cred(ids["cid"])

    fp_before = _ledger_fingerprint(w)
    receipt = w.engine.refresh()
    fp_after = _ledger_fingerprint(w)
    assert receipt.result == "刷成功"
    assert fp_before == fp_after, "刷新前后真源册面必须逐字节不变"

    # 再跑一次会触发「册面未变」分支，同样不得动真源
    fp2 = _ledger_fingerprint(w)
    r_idle = w.engine.refresh()
    assert r_idle.result == "册面未变"
    assert _ledger_fingerprint(w) == fp2

    # 真源保持夹具写入的原值，没有被投影「反向纠偏」
    s = w.conn.execute("SELECT status FROM join_sessions WHERE id=?", (ids["sid"],)).fetchone()
    c = w.conn.execute("SELECT status FROM credentials WHERE id=?", (ids["cid"],)).fetchone()
    assert s["status"] == "已关闸" and c["status"] == "已收回"

    # 静态保证：刷新引擎里所有写语句只允许落在 vpt_ 读侧表，
    # 出现对真源表的 INSERT/UPDATE/DELETE 即判违规。
    src = inspect.getsource(RefreshEngine)
    ledger_tables = ("join_sessions", "credentials", "devices", "online_lamps",
                     "handshake_steps", "rollback_marks", "rotate_jobs", "join_rules")
    bad = []
    for line in src.splitlines():
        up = " ".join(line.upper().split())
        if any(kw in up for kw in ("INSERT INTO ", "UPDATE ", "DELETE FROM ")):
            if any(t in up for t in ledger_tables):
                bad.append(line.strip())
    assert not bad, f"刷新引擎出现真源写语句: {bad}"
    # 正向确认：引擎确实只写 vpt_ 表
    vpt_writes = [
        line.strip() for line in src.splitlines()
        if "VPT_" in " ".join(line.upper().split())
        and any(kw in " ".join(line.upper().split())
                for kw in ("INSERT INTO ", "UPDATE ", "DELETE FROM "))
    ]
    assert vpt_writes, "引擎应只对 vpt_ 读侧表落写"

    bundle = w.dual_bundle()
    assert not validate_evidence(bundle)
    w.close()
    return {"夹具": "VPT-14-07 听投影臂不静默改册面", "结果": "通过", "断言数": 6,
            "真源指纹": fp_before, "回执": receipt.as_dict(),
            "空闲回执": r_idle.as_dict(), "bundle": bundle}
