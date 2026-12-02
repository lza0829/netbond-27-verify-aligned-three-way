"""读侧投影：从册面快照重算投影行与摘要卡片。

铁律：本模块对册面只读。投影可以被刷新重建，但任何刷新都不得回写
devices/join_sessions/credentials 等真源表（听投影臂静默改册面即判违规）。
"""
from __future__ import annotations

import copy
import sqlite3
from dataclasses import dataclass


@dataclass
class ProjState:
    """投影的可整体回滚状态（半截失败时原样还原，摘要不得留脏投影）。"""

    meta: dict
    rows: list[dict]
    summary: dict


def compute_rows(snap) -> list[dict]:
    """从册面快照确定性重算全部投影行。"""
    rows: list[dict] = []
    for d in snap.devices:
        rows.append(
            dict(kind="设备", ref_id=d["id"], state=d["join_state"],
                 detail=f"{d['name']}·{d['serial']}", ledger_ver=snap.head)
        )
    for s in snap.sessions:
        rows.append(
            dict(kind="会话", ref_id=s["id"], state=s["status"],
                 detail=f"设备{s['device_id']}·窗{s['window_sec']}s·{s['detail']}",
                 ledger_ver=snap.head)
        )
    for c in snap.credentials:
        rows.append(
            dict(kind="凭证", ref_id=c["id"], state=c["status"],
                 detail=f"设备{c['device_id']}·v{c['token_ver']}·{c['ssid']}",
                 ledger_ver=snap.head)
        )
    for l in snap.lamps:
        rows.append(
            dict(kind="在线", ref_id=l["device_id"], state=l["lamp"],
                 detail=f"灯·{l['updated_at']}", ledger_ver=snap.head)
        )
    for h in snap.handshakes:
        rows.append(
            dict(kind="握手", ref_id=h["id"], state=h["result"],
                 detail=f"会话{h['session_id']}·步{h['step_no']}", ledger_ver=snap.head)
        )
    for r in snap.rotates:
        rows.append(
            dict(kind="轮换", ref_id=r["id"], state=r["status"],
                 detail=f"设备{r['device_id']}·新证{r['new_cred_id']}", ledger_ver=snap.head)
        )
    for rb in snap.rollbacks:
        rows.append(
            dict(kind="回退", ref_id=rb["id"], state=rb["kind"],
                 detail=f"会话{rb['session_id']}·{rb['note']}", ledger_ver=snap.head)
        )
    return rows


def compute_summary(rows: list[dict], ledger_head: int, proj_version: int) -> dict:
    """摘要只由投影行计数，绝不直接查册面（否则就是「摘要数字皮」）。"""
    def cnt(kind: str, states: tuple[str, ...] | None = None) -> int:
        return sum(
            1 for r in rows
            if r["kind"] == kind and (states is None or r["state"] in states)
        )

    return {
        "在册设备": cnt("设备", ("待入网", "已入网")),
        "开闸中会话": cnt("会话", ("开闸中", "握手中")),
        "有效凭证": cnt("凭证", ("有效",)),
        "在线灯亮": cnt("在线", ("亮",)),
        "proj_version": proj_version,
        "ledger_head": ledger_head,
    }


class Projection:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # ---- 状态整体快照/还原（事务回滚的物理基础）-----------------------
    def capture(self) -> ProjState:
        meta = dict(self.conn.execute("SELECT * FROM vpt_proj_meta WHERE id=1").fetchone())
        rows = [dict(r) for r in self.conn.execute(
            "SELECT kind,ref_id,state,detail,ledger_ver FROM vpt_proj_rows ORDER BY kind,ref_id"
        )]
        summary = dict(self.conn.execute("SELECT * FROM vpt_summary WHERE id=1").fetchone())
        return ProjState(meta=meta, rows=rows, summary=summary)

    def restore(self, st: ProjState) -> None:
        self.conn.execute("DELETE FROM vpt_proj_rows")
        self.conn.executemany(
            "INSERT INTO vpt_proj_rows(kind,ref_id,state,detail,ledger_ver) VALUES (?,?,?,?,?)",
            [(r["kind"], r["ref_id"], r["state"], r["detail"], r["ledger_ver"]) for r in st.rows],
        )
        self.conn.execute(
            "UPDATE vpt_proj_meta SET ledger_head=?, proj_version=?, refreshed_at=?, refreshing=? WHERE id=1",
            (st.meta["ledger_head"], st.meta["proj_version"],
             st.meta["refreshed_at"], st.meta["refreshing"]),
        )
        s = st.summary
        self.conn.execute(
            "UPDATE vpt_summary SET 在册设备=?,开闸中会话=?,有效凭证=?,在线灯亮=?,"
            "proj_version=?,ledger_head=? WHERE id=1",
            (s["在册设备"], s["开闸中会话"], s["有效凭证"], s["在线灯亮"],
             s["proj_version"], s["ledger_head"]),
        )

    # ---- 原子重写 ------------------------------------------------------
    def rewrite(self, rows: list[dict], summary: dict, ledger_head: int,
                proj_version: int, at: str) -> None:
        self.conn.execute("DELETE FROM vpt_proj_rows")
        self.conn.executemany(
            "INSERT INTO vpt_proj_rows(kind,ref_id,state,detail,ledger_ver) VALUES (?,?,?,?,?)",
            [(r["kind"], r["ref_id"], r["state"], r["detail"], r["ledger_ver"]) for r in rows],
        )
        self.conn.execute(
            "UPDATE vpt_summary SET 在册设备=?,开闸中会话=?,有效凭证=?,在线灯亮=?,"
            "proj_version=?,ledger_head=? WHERE id=1",
            (summary["在册设备"], summary["开闸中会话"], summary["有效凭证"],
             summary["在线灯亮"], proj_version, ledger_head),
        )
        self.conn.execute(
            "UPDATE vpt_proj_meta SET ledger_head=?, proj_version=?, refreshed_at=?, refreshing=0"
            " WHERE id=1",
            (ledger_head, proj_version, at),
        )

    def mark_refreshing(self, flag: int) -> None:
        self.conn.execute("UPDATE vpt_proj_meta SET refreshing=? WHERE id=1", (flag,))

    # ---- 读侧查询 ------------------------------------------------------
    def meta(self) -> dict:
        return dict(self.conn.execute("SELECT * FROM vpt_proj_meta WHERE id=1").fetchone())

    def summary(self) -> dict:
        return dict(self.conn.execute("SELECT * FROM vpt_summary WHERE id=1").fetchone())

    def rows(self, kind: str | None = None) -> list[dict]:
        if kind is None:
            return [dict(r) for r in self.conn.execute(
                "SELECT kind,ref_id,state,detail,ledger_ver FROM vpt_proj_rows ORDER BY kind,ref_id"
            )]
        return [dict(r) for r in self.conn.execute(
            "SELECT kind,ref_id,state,detail,ledger_ver FROM vpt_proj_rows WHERE kind=? ORDER BY ref_id",
            (kind,),
        )]

    def row(self, kind: str, ref_id: int) -> dict | None:
        r = self.conn.execute(
            "SELECT kind,ref_id,state,detail,ledger_ver FROM vpt_proj_rows WHERE kind=? AND ref_id=?",
            (kind, ref_id),
        ).fetchone()
        return dict(r) if r else None

    def is_lagging(self, current_head: int) -> bool:
        """投影水位落后册面即滞后（半截态 refreshing=1 也算未对齐）。"""
        m = self.meta()
        return m["refreshing"] == 1 or m["ledger_head"] < current_head

    def lag_marker(self, current_head: int) -> dict:
        m = self.meta()
        return {
            "滞后": self.is_lagging(current_head),
            "投影水位": m["ledger_head"],
            "册面水位": current_head,
            "半截态": m["refreshing"] == 1,
            "落后量": max(0, current_head - m["ledger_head"]),
        }

    def fingerprint(self) -> str:
        """投影指纹：供两臂/回执复核，不依赖摘要数字皮。"""
        import hashlib
        m = self.meta()
        payload = repr(sorted((r["kind"], r["ref_id"], r["state"]) for r in self.rows()))
        payload += f"|v{m['proj_version']}|h{m['ledger_head']}|r{m['refreshing']}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
