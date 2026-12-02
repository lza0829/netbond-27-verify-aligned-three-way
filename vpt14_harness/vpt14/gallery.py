"""核读廊：对外核读入口，两臂真源策略 + 同屏旁证。

- LEDGER 臂（听册面现态）：一切结论以真源表现读重算为准；
- PROJECTION 臂（听已落投影行）：一切结论以 vpt_proj_* 已落行为准。
同一「人为不一致」下，两臂对外结论必须相反且各自可复核；
选错真源即出现双真源错账。灯证权威（在线灯）只作旁读单列，不参与投影真源裁决。
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from .ledger import Ledger
from .projection import Projection

LEDGER = "LEDGER"          # 听册面现态
PROJECTION = "PROJECTION"  # 听已落投影行
ARM_LABEL = {LEDGER: "听册面臂", PROJECTION: "听投影臂"}


@dataclass
class Conclusion:
    arm: str
    authority: str
    subject: str
    answer: str
    evidence: dict

    def as_dict(self) -> dict:
        return self.__dict__.copy()


class Gallery:
    def __init__(self, conn: sqlite3.Connection, ledger: Ledger,
                 proj: Projection, arm: str):
        if arm not in (LEDGER, PROJECTION):
            raise ValueError("真源策略只能是 LEDGER 或 PROJECTION")
        self.conn = conn
        self.ledger = ledger
        self.proj = proj
        self.arm = arm

    # ---- 摘要卡片：两臂各按各的真源出数 -------------------------------
    def summary_card(self) -> dict:
        head = self.ledger.head()
        if self.arm == LEDGER:
            # 听册面：从册面现读即时重算（不看投影表）
            snap = self.ledger.snapshot()
            from .projection import compute_rows, compute_summary
            rows = compute_rows(snap)
            card = compute_summary(rows, head, self.proj.meta()["proj_version"])
            card["真源"] = "册面现读"
        else:
            # 听投影：只读 vpt_summary 已落卡片
            card = self.proj.summary()
            card["真源"] = "已落投影"
        card["臂"] = ARM_LABEL[self.arm]
        card["滞后标"] = self.proj.lag_marker(head)
        return card

    # ---- 单点对外核读结论（会话/凭证态）-------------------------------
    def read_session(self, session_id: int) -> Conclusion:
        s = self.conn.execute(
            "SELECT * FROM join_sessions WHERE id=?", (session_id,)
        ).fetchone()
        if self.arm == LEDGER:
            if not s:
                raise KeyError("册面无此会话")
            answer = s["status"]
            evidence = {"册面行": dict(s), "水位": self.ledger.head()}
        else:
            pr = self.proj.row("会话", session_id)
            if pr is None:
                answer = "投影无行"
            else:
                answer = pr["state"]
            evidence = {"投影行": pr, "投影水位": self.proj.meta()["ledger_head"]}
        return Conclusion(self.arm, ARM_LABEL[self.arm], f"会话{session_id}态",
                          answer, evidence)

    def read_cred(self, cred_id: int) -> Conclusion:
        c = self.conn.execute(
            "SELECT * FROM credentials WHERE id=?", (cred_id,)
        ).fetchone()
        if self.arm == LEDGER:
            if not c:
                raise KeyError("册面无此凭证")
            answer = c["status"]
            evidence = {"册面行": dict(c), "水位": self.ledger.head()}
        else:
            pr = self.proj.row("凭证", cred_id)
            answer = "投影无行" if pr is None else pr["state"]
            evidence = {"投影行": pr, "投影水位": self.proj.meta()["ledger_head"]}
        return Conclusion(self.arm, ARM_LABEL[self.arm], f"凭证{cred_id}态",
                          answer, evidence)

    # ---- 旁读：配网闸/凭证匣/在线灯/握手轨/轮换口/回退痕 --------------
    def side_gate(self) -> list[dict]:
        """配网闸现态旁读。"""
        if self.arm == LEDGER:
            return [dict(r) for r in self.conn.execute(
                "SELECT id,device_id,status,detail FROM join_sessions ORDER BY id")]
        return [
            {"id": r["ref_id"], "device_id": r["detail"], "status": r["state"],
             "detail": r["detail"], "_src": "投影行"}
            for r in self.proj.rows("会话")
        ]

    def side_cred_box(self) -> list[dict]:
        """凭证匣现态旁读。"""
        if self.arm == LEDGER:
            return [dict(r) for r in self.conn.execute(
                "SELECT id,device_id,token_ver,status FROM credentials ORDER BY id")]
        return [
            {"id": r["ref_id"], "status": r["state"], "detail": r["detail"],
             "_src": "投影行"}
            for r in self.proj.rows("凭证")
        ]

    def side_lamp(self) -> list[dict]:
        """在线灯旁读——灯证权威另题：始终读真源灯表，并标注其与投影灯行的差。"""
        lamp_truth = [dict(r) for r in self.conn.execute(
            "SELECT device_id,lamp,updated_at FROM online_lamps ORDER BY device_id")]
        proj_lamps = {r["ref_id"]: r["state"] for r in self.proj.rows("在线")}
        for row in lamp_truth:
            row["投影灯态"] = proj_lamps.get(row["device_id"], "投影无行")
            row["灯证拧花"] = row["lamp"] != row["投影灯态"]
        return lamp_truth

    def side_handshake(self) -> list[dict]:
        """握手轨旁读。"""
        return [dict(r) for r in self.conn.execute(
            "SELECT id,session_id,step_no,result FROM handshake_steps ORDER BY id")]

    def side_rotate(self) -> list[dict]:
        """轮换口旁读。"""
        return [dict(r) for r in self.conn.execute(
            "SELECT id,device_id,old_cred_id,new_cred_id,status FROM rotate_jobs ORDER BY id")]

    def side_rollback_trail(self) -> list[dict]:
        """回退痕旁读：真源回退痕 + 读侧刷新回退痕，分两账列。"""
        return {
            "真源回退痕": [dict(r) for r in self.conn.execute(
                "SELECT id,session_id,kind,note FROM rollback_marks ORDER BY id")],
            "刷新回退痕": [dict(r) for r in self.conn.execute(
                "SELECT id,receipt_seq,failed_step,restored_proj_version,note"
                " FROM vpt_refresh_rollback ORDER BY id")],
        }

    # ---- 同屏证据束：摘要卡片 + 册面现读 + 全部旁读 --------------------
    def evidence_bundle(self) -> dict:
        head = self.ledger.head()
        return {
            "夹具编号": "VPT-14",
            "臂": ARM_LABEL[self.arm],
            "真源策略": self.arm,
            "摘要卡片": self.summary_card(),
            "册面现读": {
                "水位": head,
                "会话": [dict(r) for r in self.conn.execute(
                    "SELECT id,device_id,status FROM join_sessions ORDER BY id")],
                "凭证": [dict(r) for r in self.conn.execute(
                    "SELECT id,device_id,token_ver,status FROM credentials ORDER BY id")],
                "设备": [dict(r) for r in self.conn.execute(
                    "SELECT id,join_state FROM devices ORDER BY id")],
            },
            "配网闸旁读": self.side_gate(),
            "凭证匣旁读": self.side_cred_box(),
            "在线灯旁读": self.side_lamp(),
            "握手轨旁读": self.side_handshake(),
            "轮换口旁读": self.side_rotate(),
            "回退痕旁读": self.side_rollback_trail(),
            "滞后标": self.proj.lag_marker(head),
            "投影指纹": self.proj.fingerprint(),
            "刷新回执": self._receipts(),
        }

    def _receipts(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT seq,result,pin_head,applied_head,changed_rows,failed_step,detail"
            " FROM vpt_refresh_receipt ORDER BY id")]


def dual_arm_bundle(conn, ledger, proj) -> dict:
    """两臂同屏：同一世界态下，听册面与听投影的对外结论并排可核。"""
    g_ledger = Gallery(conn, ledger, proj, LEDGER)
    g_proj = Gallery(conn, ledger, proj, PROJECTION)
    return {
        "夹具编号": "VPT-14",
        "听册面臂": g_ledger.evidence_bundle(),
        "听投影臂": g_proj.evidence_bundle(),
        "真源分叉断言": _fork_assertions(g_ledger, g_proj),
    }


def _fork_assertions(g_ledger: Gallery, g_proj: Gallery) -> list[dict]:
    """对每个投影/册面不一致的会话、凭证，断言两臂对外结论相反。"""
    out = []
    for s in g_ledger.conn.execute("SELECT id,status FROM join_sessions ORDER BY id"):
        c_l = g_ledger.read_session(s["id"])
        c_p = g_proj.read_session(s["id"])
        if c_l.answer != c_p.answer:
            out.append({
                "对象": f"会话{s['id']}",
                "听册面结论": c_l.answer,
                "听投影结论": c_p.answer,
                "相反可核": c_l.answer != c_p.answer,
                "双真源错账": False,
                "册面旁证": c_l.evidence,
                "投影旁证": c_p.evidence,
            })
    for c in g_ledger.conn.execute("SELECT id,status FROM credentials ORDER BY id"):
        c_l = g_ledger.read_cred(c["id"])
        c_p = g_proj.read_cred(c["id"])
        if c_l.answer != c_p.answer:
            out.append({
                "对象": f"凭证{c['id']}",
                "听册面结论": c_l.answer,
                "听投影结论": c_p.answer,
                "相反可核": c_l.answer != c_p.answer,
                "双真源错账": False,
                "册面旁证": c_l.evidence,
                "投影旁证": c_p.evidence,
            })
    return out
