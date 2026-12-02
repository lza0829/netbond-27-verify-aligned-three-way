"""投影刷新引擎。

流程（每一步都可被失败注入打断，以验证半截回滚）：
  1. pin：钉住进入时的册面水位 head_pin（之后并发开闸不改这个快照）
  2. 若 head_pin == 投影已对齐水位 -> 回执「册面未变」，投影一行不动
  3. 捕获投影整体状态（回滚锚点），置 refreshing=1（半截态/在线灯旁读可翻出）
  4. 分步重算：设备 -> 会话 -> 凭证 -> 在线 -> 握手 -> 轮换 -> 回退 -> 摘要
  5. 任一步抛错：restore 回锚点、留读侧回退痕、回执「半截回滚」，摘要不留脏投影
  6. 全成：推进水位/版本、refreshing=0、回执「刷成功」

引擎对册面连接只做 SELECT；写册面的方法一个都不暴露（听投影臂无法借刷新改真源）。
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from .ledger import Ledger
from .projection import Projection, compute_rows, compute_summary

STEPS = ("设备", "会话", "凭证", "在线", "握手", "轮换", "回退", "摘要")


@dataclass
class Receipt:
    seq: int
    result: str            # 刷成功 | 册面未变 | 半截回滚
    pin_head: int
    applied_head: int | None
    changed_rows: int
    failed_step: str | None
    started_at: str
    finished_at: str | None
    detail: str
    drift: bool            # 刷新期间册面又被推进（刷新与开闸并发）

    def as_dict(self) -> dict:
        return self.__dict__.copy()


class RefreshFailure(Exception):
    def __init__(self, step: str):
        super().__init__(f"注入失败@{step}")
        self.step = step


class RefreshEngine:
    def __init__(self, conn: sqlite3.Connection, ledger: Ledger, proj: Projection):
        self.conn = conn
        self.ledger = ledger
        self.proj = proj
        self._seq = 0
        self._tick = 0

    def _ts(self) -> str:
        self._tick += 1
        return f"R{self._seq:03d}-{self._tick:02d}"

    def _write_receipt(self, r: Receipt) -> None:
        self.conn.execute(
            "INSERT INTO vpt_refresh_receipt(seq,result,started_at,finished_at,pin_head,"
            "applied_head,changed_rows,failed_step,detail) VALUES (?,?,?,?,?,?,?,?,?)",
            (r.seq, r.result, r.started_at, r.finished_at, r.pin_head, r.applied_head,
             r.changed_rows, r.failed_step, r.detail),
        )

    def latest_receipt(self) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM vpt_refresh_receipt ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    def rollback_trail(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM vpt_refresh_rollback ORDER BY id"
        )]

    def refresh(self, fail_at: str | None = None,
                interleave=None) -> Receipt:
        """执行一次刷新。

        fail_at:  在指定步骤注入失败（半截刷新夹具）。
        interleave: 在 pin 之后、重算之前调用的回调（模拟刷新与开闸并发：
                    回调里对册面开闸/改态，pin 快照不受影响，回执标 drift=True）。
        """
        self._seq += 1
        seq = self._seq
        started = self._ts()
        if fail_at is not None and fail_at not in STEPS:
            raise ValueError(f"未知失败注入步:{fail_at}，可选 {STEPS}")

        # 1. pin 册面快照（含水位）
        snap = self.ledger.snapshot()
        pin_head = snap.head
        meta_before = self.proj.meta()

        # 并发交错：册面前进，但 pin 快照不变
        drift = False
        if interleave is not None:
            interleave()
            drift = self.ledger.head() != pin_head

        # 2. 册面未变（且无在途半截）：投影不动，回执明确区分
        if pin_head == meta_before["ledger_head"] and meta_before["refreshing"] == 0:
            r = Receipt(
                seq=seq, result="册面未变", pin_head=pin_head, applied_head=pin_head,
                changed_rows=0, failed_step=None, started_at=started,
                finished_at=self._ts(), detail="投影水位已齐，无需重算", drift=drift,
            )
            self._write_receipt(r)
            return r

        # 3. 锚点 + 半截态
        anchor = self.proj.capture()
        fp_before = self.proj.fingerprint()
        self.proj.mark_refreshing(1)

        try:
            # 4. 分步重算：设备步失败在取数前注入，其余步骤在落库前注入
            if fail_at == "设备":
                raise RefreshFailure("设备")
            rows = compute_rows(snap)

            # 摘要步失败：先把投影行物理写成半截脏投影再炸，
            # 验证回滚能把脏行连摘要一并还原；其余步失败在落库前触发。
            if fail_at == "摘要":
                self._stage_rows(rows, pin_head, commit=False)
                raise RefreshFailure("摘要")
            if fail_at is not None and fail_at in STEPS[:-1]:
                raise RefreshFailure(fail_at)

            old_states = {(r["kind"], r["ref_id"]): r["state"] for r in self.proj.rows()}
            new_version = meta_before["proj_version"] + 1
            summary = compute_summary(rows, pin_head, new_version)
            self.proj.rewrite(rows, summary, pin_head, new_version, self._ts())
            changed = sum(
                1 for r in rows
                if old_states.get((r["kind"], r["ref_id"])) != r["state"]
            )
            r = Receipt(
                seq=seq, result="刷成功", pin_head=pin_head, applied_head=pin_head,
                changed_rows=len(rows), failed_step=None, started_at=started,
                finished_at=self._ts(),
                detail=f"重算{len(rows)}行·版本{new_version}·漂移={'是' if drift else '否'}",
                drift=drift,
            )
            self._write_receipt(r)
            return r

        except RefreshFailure as e:
            # 5. 整体回滚到锚点：摘要与投影行一并还原，不留脏投影
            self.proj.restore(anchor)
            restored = self.proj.meta()["proj_version"]
            self.conn.execute(
                "INSERT INTO vpt_refresh_rollback(receipt_seq,at,failed_step,"
                "restored_proj_version,note) VALUES (?,?,?,?,?)",
                (seq, self._ts(), e.step, restored,
                 f"半截刷新@{e.step}已回滚·指纹{fp_before}"),
            )
            r = Receipt(
                seq=seq, result="半截回滚", pin_head=pin_head, applied_head=None,
                changed_rows=0, failed_step=e.step, started_at=started,
                finished_at=self._ts(),
                detail=f"在{e.step}步中断，投影回滚至版本{restored}", drift=drift,
            )
            self._write_receipt(r)
            return r

    def _stage_rows(self, rows: list[dict], head: int, commit: bool) -> None:
        """半截态专用：把已完成步骤的行物理写入（摘要步失败前的脏投影）。"""
        self.conn.execute("DELETE FROM vpt_proj_rows")
        self.conn.executemany(
            "INSERT INTO vpt_proj_rows(kind,ref_id,state,detail,ledger_ver) VALUES (?,?,?,?,?)",
            [(r["kind"], r["ref_id"], r["state"], r["detail"], head) for r in rows],
        )
        # 故意不更新 vpt_summary、不推进水位——这正是「脏半截态」
        self.proj.mark_refreshing(1)
