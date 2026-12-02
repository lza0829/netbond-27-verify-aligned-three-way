"""VPT-14 核读投影真源路由。

对外核读两臂：
- GET /api/VPT-14/核读廊/听册面   : 钉册面现态，现读重算
- GET /api/VPT-14/核读廊/听投影   : 钉已落投影行
- GET /api/VPT-14/核读廊/双臂对拍 : 同一世界态两臂并排，含真源分叉断言
- POST /api/VPT-14/投影/刷新      : 刷新（可选 fail_at 演示半截回滚）
- GET /api/VPT-14/投影/滞后标 / 回执 / 回退痕
灯证权威只在旁读单列，不参与投影真源裁决。
"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.db import db
from app.services.common import row_dict
from app.services.vpt_projection import (
    LEDGER, PROJECTION, ARM_LABEL, ensure_vpt_schema, lag_marker,
    ledger_head, refresh_projection, summary_by_arm,
)

router = APIRouter(prefix="/VPT-14", tags=["VPT-14核读投影"])


class RefreshIn(BaseModel):
    fail_at: str | None = None


def _proj_rows(conn, kind: str | None = None):
    sql = "SELECT kind,ref_id,state,detail,ledger_ver FROM vpt_proj_rows"
    if kind:
        return [row_dict(r) for r in conn.execute(sql + " WHERE kind=? ORDER BY ref_id", (kind,))]
    return [row_dict(r) for r in conn.execute(sql + " ORDER BY kind,ref_id")]


def _read_one(conn, kind: str, ref_id: int, arm: str) -> dict:
    if arm == LEDGER:
        table = {"会话": "join_sessions", "凭证": "credentials"}[kind]
        col = "status"
        row = conn.execute(f"SELECT * FROM {table} WHERE id=?", (ref_id,)).fetchone()
        if not row:
            return {"对象": f"{kind}{ref_id}", "臂": ARM_LABEL[arm], "结论": "册面无行",
                    "旁证": None}
        return {"对象": f"{kind}{ref_id}", "臂": ARM_LABEL[arm], "结论": row[col],
                "旁证": row_dict(row)}
    row = conn.execute(
        "SELECT kind,ref_id,state,detail,ledger_ver FROM vpt_proj_rows"
        " WHERE kind=? AND ref_id=?", (kind, ref_id)
    ).fetchone()
    return {"对象": f"{kind}{ref_id}", "臂": ARM_LABEL[arm],
            "结论": row["state"] if row else "投影无行", "旁证": row_dict(row) if row else None}


def _side_reads(conn) -> dict:
    return {
        "配网闸旁读": [row_dict(r) for r in conn.execute(
            "SELECT id,device_id,status,detail FROM join_sessions ORDER BY id")],
        "凭证匣旁读": [row_dict(r) for r in conn.execute(
            "SELECT id,device_id,token_ver,status FROM credentials ORDER BY id")],
        "在线灯旁读": [row_dict(r) for r in conn.execute(
            "SELECT device_id,lamp,updated_at FROM online_lamps ORDER BY device_id")],
        "握手轨旁读": [row_dict(r) for r in conn.execute(
            "SELECT id,session_id,step_no,result FROM handshake_steps ORDER BY id")],
        "轮换口旁读": [row_dict(r) for r in conn.execute(
            "SELECT id,device_id,old_cred_id,new_cred_id,status FROM rotate_jobs ORDER BY id")],
        "回退痕旁读": {
            "真源回退痕": [row_dict(r) for r in conn.execute(
                "SELECT id,session_id,kind,note FROM rollback_marks ORDER BY id")],
            "刷新回退痕": [row_dict(r) for r in conn.execute(
                "SELECT id,receipt_seq,failed_step,restored_proj_version,note"
                " FROM vpt_refresh_rollback ORDER BY id")],
        },
    }


def _arm_bundle(conn, arm: str) -> dict:
    return {
        "夹具编号": "VPT-14",
        "臂": ARM_LABEL[arm],
        "真源策略": arm,
        "摘要卡片": summary_by_arm(conn, arm),
        "册面现读": {
            "水位": ledger_head(conn),
            "会话": [row_dict(r) for r in conn.execute(
                "SELECT id,device_id,status FROM join_sessions ORDER BY id")],
            "凭证": [row_dict(r) for r in conn.execute(
                "SELECT id,device_id,token_ver,status FROM credentials ORDER BY id")],
        },
        **_side_reads(conn),
        "滞后标": lag_marker(conn),
        "投影行": _proj_rows(conn),
        "刷新回执": [row_dict(r) for r in conn.execute(
            "SELECT seq,result,pin_head,applied_head,changed_rows,failed_step,drift,detail"
            " FROM vpt_refresh_receipt ORDER BY id")],
    }


def _fork_assertions(conn) -> list[dict]:
    out = []
    for kind, table in (("会话", "join_sessions"), ("凭证", "credentials")):
        for r in conn.execute(f"SELECT id,status FROM {table} ORDER BY id"):
            c_ledger = _read_one(conn, kind, r["id"], LEDGER)
            c_proj = _read_one(conn, kind, r["id"], PROJECTION)
            if c_ledger["结论"] != c_proj["结论"]:
                out.append({
                    "对象": f"{kind}{r['id']}",
                    "听册面结论": c_ledger["结论"],
                    "听投影结论": c_proj["结论"],
                    "相反可核": c_ledger["结论"] != c_proj["结论"],
                    "双真源错账": False,
                    "册面旁证": c_ledger["旁证"],
                    "投影旁证": c_proj["旁证"],
                })
    return out


@router.get("/核读廊/听册面")
def read_ledger_arm():
    with db() as conn:
        ensure_vpt_schema(conn)
        return _arm_bundle(conn, LEDGER)


@router.get("/核读廊/听投影")
def read_projection_arm():
    with db() as conn:
        ensure_vpt_schema(conn)
        return _arm_bundle(conn, PROJECTION)


@router.get("/核读廊/双臂对拍")
def dual_arm():
    with db() as conn:
        ensure_vpt_schema(conn)
        return {
            "夹具编号": "VPT-14",
            "听册面臂": _arm_bundle(conn, LEDGER),
            "听投影臂": _arm_bundle(conn, PROJECTION),
            "真源分叉断言": _fork_assertions(conn),
        }


@router.post("/投影/刷新")
def refresh(body: RefreshIn | None = None):
    with db() as conn:
        ensure_vpt_schema(conn)
        fail_at = body.fail_at if body else None
        return refresh_projection(conn, fail_at=fail_at)


@router.get("/投影/滞后标")
def lag():
    with db() as conn:
        return {"夹具编号": "VPT-14", **lag_marker(conn)}


@router.get("/投影/回执")
def receipts():
    with db() as conn:
        ensure_vpt_schema(conn)
        return [row_dict(r) for r in conn.execute(
            "SELECT * FROM vpt_refresh_receipt ORDER BY id")]


@router.get("/投影/回退痕")
def rollback_trail():
    with db() as conn:
        ensure_vpt_schema(conn)
        return [row_dict(r) for r in conn.execute(
            "SELECT * FROM vpt_refresh_rollback ORDER BY id")]
