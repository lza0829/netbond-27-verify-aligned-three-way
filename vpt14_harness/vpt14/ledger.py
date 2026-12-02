"""册面（核读真源）。

只写真源表，绝不触碰 vpt_ 投影表——投影刷新是另一条只读册面的路。
水位 head：每接受一次真源变更 +1，供刷新时 pin 住快照、判定漂移与「册面未变」。
时钟用确定性逻辑时钟，保证旁证可复算、可同屏对齐。
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass
class LedgerSnapshot:
    """某一水位下的册面只读快照（刷新中途开闸也不会污染它）。"""

    head: int
    devices: list[dict]
    sessions: list[dict]
    credentials: list[dict]
    lamps: list[dict]
    handshakes: list[dict]
    rotates: list[dict]
    rollbacks: list[dict]


class Ledger:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._tick = 0

    # ---- 逻辑时钟/水位 -------------------------------------------------
    def _ts(self) -> str:
        self._tick += 1
        return f"T{self._tick:04d}"

    def _bump(self) -> None:
        """任何真源写入都推进册面版本（含 UPDATE 改态）。"""
        self.conn.execute("UPDATE ledger_meta SET version = version + 1 WHERE id=1")

    def head(self) -> int:
        return self.conn.execute("SELECT version FROM ledger_meta WHERE id=1").fetchone()["version"]

    # ---- 真源写操作（与 backend 路由同语义）---------------------------
    def add_device(self, name: str, serial: str, note: str = "") -> int:
        cur = self.conn.execute(
            "INSERT INTO devices(name, serial, join_state, note) VALUES (?,?,?,?)",
            (name, serial, "待入网", note),
        )
        self._bump()
        return cur.lastrowid

    def open_session(self, device_id: int, window_sec: int = 120) -> int:
        d = self.conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        if not d:
            raise KeyError("设备不存在")
        if d["join_state"] == "已撤":
            raise ValueError("已撤设备不可开闸")
        clash = self.conn.execute(
            "SELECT id FROM join_sessions WHERE device_id=? AND status IN ('开闸中','握手中')",
            (device_id,),
        ).fetchone()
        if clash:
            raise ValueError("已有开闸会话，互斥拒开")
        cur = self.conn.execute(
            "INSERT INTO join_sessions(device_id,status,window_sec,opened_at,detail)"
            " VALUES (?,?,?,?,?)",
            (device_id, "开闸中", window_sec, self._ts(), "配网窗已开"),
        )
        self._bump()
        return cur.lastrowid

    def close_session(self, session_id: int) -> None:
        s = self.conn.execute("SELECT * FROM join_sessions WHERE id=?", (session_id,)).fetchone()
        if not s:
            raise KeyError("会话不存在")
        if s["status"] in ("已关闸", "已回退"):
            raise ValueError("会话已收口")
        self.conn.execute(
            "UPDATE join_sessions SET status='已关闸', closed_at=? WHERE id=?",
            (self._ts(), session_id),
        )
        self._bump()

    def issue_cred(self, device_id: int, session_id: int, ssid: str = "home-edge") -> int:
        s = self.conn.execute("SELECT * FROM join_sessions WHERE id=?", (session_id,)).fetchone()
        if not s:
            raise KeyError("会话不存在")
        if s["device_id"] != device_id:
            raise ValueError("会话与设备不匹配")
        if s["status"] not in ("开闸中", "握手中"):
            raise ValueError("会话未开闸，拒下发")
        ver = self.conn.execute(
            "SELECT COALESCE(MAX(token_ver),0)+1 AS v FROM credentials WHERE device_id=?",
            (device_id,),
        ).fetchone()["v"]
        cur = self.conn.execute(
            "INSERT INTO credentials(device_id,session_id,ssid,token_ver,status,issued_at)"
            " VALUES (?,?,?,?,?,?)",
            (device_id, session_id, ssid, ver, "有效", self._ts()),
        )
        cid = cur.lastrowid
        self.conn.execute(
            "UPDATE join_sessions SET status='握手中', detail=? WHERE id=?",
            ("凭证已下发，待握手", session_id),
        )
        self._bump()
        return cid

    def revoke_cred(self, cred_id: int) -> None:
        """直接改凭证态（制造「改凭证状态后投影未刷」的真源动作）。"""
        c = self.conn.execute("SELECT * FROM credentials WHERE id=?", (cred_id,)).fetchone()
        if not c:
            raise KeyError("凭证不存在")
        self.conn.execute(
            "UPDATE credentials SET status='已收回', revoked_at=? WHERE id=?",
            (self._ts(), cred_id),
        )
        self._bump()

    def set_session_status(self, session_id: int, status: str, detail: str = "") -> None:
        """直接改会话态（制造「改会话状态后投影未刷」的真源动作）。"""
        s = self.conn.execute("SELECT * FROM join_sessions WHERE id=?", (session_id,)).fetchone()
        if not s:
            raise KeyError("会话不存在")
        self.conn.execute(
            "UPDATE join_sessions SET status=?, detail=? WHERE id=?",
            (status, detail or f"直改->{status}", session_id),
        )
        self._bump()

    def rollback(self, session_id: int, note: str = "半截回退") -> int:
        s = self.conn.execute("SELECT * FROM join_sessions WHERE id=?", (session_id,)).fetchone()
        if not s:
            raise KeyError("会话不存在")
        if s["status"] in ("已入网", "已关闸", "已回退"):
            raise ValueError("会话已收口，拒回退")
        self.conn.execute(
            "UPDATE credentials SET status='已收回', revoked_at=? WHERE session_id=? AND status='有效'",
            (self._ts(), session_id),
        )
        cur = self.conn.execute(
            "INSERT INTO rollback_marks(session_id,kind,at,note) VALUES (?,?,?,?)",
            (session_id, "收回凭证", self._ts(), note),
        )
        self.conn.execute(
            "UPDATE join_sessions SET status='已回退', closed_at=?, detail=? WHERE id=?",
            (self._ts(), "回退·收回凭证", session_id),
        )
        self.conn.execute(
            "UPDATE devices SET join_state='待入网' WHERE id=? AND join_state!='已撤'",
            (s["device_id"],),
        )
        row = self.conn.execute(
            "SELECT id FROM online_lamps WHERE device_id=?", (s["device_id"],)
        ).fetchone()
        if row:
            self.conn.execute(
                "UPDATE online_lamps SET lamp='熄', updated_at=? WHERE device_id=?",
                (self._ts(), s["device_id"]),
            )
        self._bump()
        return cur.lastrowid

    def set_lamp(self, device_id: int, lamp: str) -> None:
        """拨灯——灯证权威另题：只写真源灯表，投影刷新不得据此静默改会话/凭证。"""
        if lamp not in ("亮", "熄", "闪"):
            raise ValueError("灯态只能是亮/熄/闪")
        row = self.conn.execute(
            "SELECT id FROM online_lamps WHERE device_id=?", (device_id,)
        ).fetchone()
        if row:
            self.conn.execute(
                "UPDATE online_lamps SET lamp=?, updated_at=? WHERE device_id=?",
                (lamp, self._ts(), device_id),
            )
        else:
            self.conn.execute(
                "INSERT INTO online_lamps(device_id,lamp,updated_at) VALUES (?,?,?)",
                (device_id, lamp, self._ts()),
            )
        self._bump()

    def add_handshake(self, session_id: int, result: str, detail: str = "") -> int:
        n = self.conn.execute(
            "SELECT COALESCE(MAX(step_no),0)+1 AS n FROM handshake_steps WHERE session_id=?",
            (session_id,),
        ).fetchone()["n"]
        cur = self.conn.execute(
            "INSERT INTO handshake_steps(session_id,step_no,result,at,detail) VALUES (?,?,?,?,?)",
            (session_id, n, result, self._ts(), detail),
        )
        self._bump()
        return cur.lastrowid

    def add_rotate_job(self, device_id: int, old_cred_id: int | None, new_cred_id: int) -> int:
        cur = self.conn.execute(
            "INSERT INTO rotate_jobs(device_id,old_cred_id,new_cred_id,status,at,detail)"
            " VALUES (?,?,?,?,?,?)",
            (device_id, old_cred_id, new_cred_id, "已完成", self._ts(), "旧证即废"),
        )
        self._bump()
        return cur.lastrowid

    def mark_online(self, device_id: int) -> None:
        """握手满三步收口：设备入网 + 灯亮（对应 backend handshake 完成支）。"""
        self.conn.execute(
            "UPDATE devices SET join_state='已入网' WHERE id=?", (device_id,)
        )
        row = self.conn.execute(
            "SELECT id FROM online_lamps WHERE device_id=?", (device_id,)
        ).fetchone()
        if row:
            self.conn.execute(
                "UPDATE online_lamps SET lamp='亮', updated_at=? WHERE device_id=?",
                (self._ts(), device_id),
            )
        else:
            self.conn.execute(
                "INSERT INTO online_lamps(device_id,lamp,updated_at) VALUES (?,?,?)",
                (device_id, "亮", self._ts()),
            )
        self._bump()

    def rotate_cred(self, device_id: int, ssid: str = "home-edge-new") -> tuple[int, int | None]:
        """轮换口：发新证、旧证即废、留轮换活（对应 backend rotate 路由）。"""
        old = self.conn.execute(
            "SELECT * FROM credentials WHERE device_id=? AND status='有效' ORDER BY id DESC LIMIT 1",
            (device_id,),
        ).fetchone()
        ver = self.conn.execute(
            "SELECT COALESCE(MAX(token_ver),0)+1 AS v FROM credentials WHERE device_id=?",
            (device_id,),
        ).fetchone()["v"]
        cur = self.conn.execute(
            "INSERT INTO credentials(device_id,session_id,ssid,token_ver,status,issued_at)"
            " VALUES (?,?,?,?,?,?)",
            (device_id, None, ssid, ver, "有效", self._ts()),
        )
        new_id = cur.lastrowid
        if old:
            self.conn.execute(
                "UPDATE credentials SET status='已收回', revoked_at=? WHERE id=?",
                (self._ts(), old["id"]),
            )
        self.conn.execute(
            "INSERT INTO rotate_jobs(device_id,old_cred_id,new_cred_id,status,at,detail)"
            " VALUES (?,?,?,?,?,?)",
            (device_id, old["id"] if old else None, new_id, "已完成", self._ts(), "旧证即废"),
        )
        self._bump()
        return new_id, old["id"] if old else None

    # ---- 快照 ----------------------------------------------------------
    def snapshot(self) -> LedgerSnapshot:
        h = self.head()

        def q(sql: str) -> list[dict]:
            return [dict(r) for r in self.conn.execute(sql).fetchall()]

        return LedgerSnapshot(
            head=h,
            devices=q("SELECT * FROM devices ORDER BY id"),
            sessions=q("SELECT * FROM join_sessions ORDER BY id"),
            credentials=q("SELECT * FROM credentials ORDER BY id"),
            lamps=q("SELECT * FROM online_lamps ORDER BY id"),
            handshakes=q("SELECT * FROM handshake_steps ORDER BY id"),
            rotates=q("SELECT * FROM rotate_jobs ORDER BY id"),
            rollbacks=q("SELECT * FROM rollback_marks ORDER BY id"),
        )
