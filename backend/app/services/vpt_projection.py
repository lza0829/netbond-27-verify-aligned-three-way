"""VPT-14 后端投影服务：读侧真源策略与刷新事务。

设计约束（站规硬钉）：
- 真源表（devices/join_sessions/credentials/...）与读侧 vpt_* 表分账；
- 本服务对真源表只读，刷新只重建 vpt_*，绝不回写真源（听投影臂静默改册面即违规）；
- 刷新在单事务内完成，任何一步失败整体回滚到刷新前，摘要不留脏投影；
- 回执三态：刷成功 / 册面未变 / 半截回滚。
"""
from __future__ import annotations

from app.services.common import now_iso

LEDGER = "LEDGER"
PROJECTION = "PROJECTION"
ARM_LABEL = {LEDGER: "听册面臂", PROJECTION: "听投影臂"}
STEPS = ("设备", "会话", "凭证", "在线", "握手", "轮换", "回退", "摘要")


def ensure_vpt_schema(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS vpt_proj_meta (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          ledger_head INTEGER NOT NULL DEFAULT 0,
          proj_version INTEGER NOT NULL DEFAULT 0,
          refreshed_at TEXT,
          refreshing INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS vpt_proj_rows (
          kind TEXT NOT NULL,
          ref_id INTEGER NOT NULL,
          state TEXT NOT NULL,
          detail TEXT NOT NULL,
          ledger_ver INTEGER NOT NULL,
          PRIMARY KEY (kind, ref_id)
        );
        CREATE TABLE IF NOT EXISTS vpt_summary (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          在册设备 INTEGER NOT NULL,
          开闸中会话 INTEGER NOT NULL,
          有效凭证 INTEGER NOT NULL,
          在线灯亮 INTEGER NOT NULL,
          proj_version INTEGER NOT NULL,
          ledger_head INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS vpt_refresh_receipt (
          id INTEGER PRIMARY KEY,
          seq INTEGER NOT NULL,
          result TEXT NOT NULL,
          started_at TEXT NOT NULL,
          finished_at TEXT,
          pin_head INTEGER NOT NULL,
          applied_head INTEGER,
          changed_rows INTEGER NOT NULL DEFAULT 0,
          failed_step TEXT,
          drift INTEGER NOT NULL DEFAULT 0,
          detail TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS vpt_refresh_rollback (
          id INTEGER PRIMARY KEY,
          receipt_seq INTEGER NOT NULL,
          at TEXT NOT NULL,
          failed_step TEXT NOT NULL,
          restored_proj_version INTEGER NOT NULL,
          note TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT OR IGNORE INTO vpt_proj_meta(id,ledger_head,proj_version,refreshing)"
        " VALUES (1,0,0,0)"
    )
    conn.execute(
        "INSERT OR IGNORE INTO vpt_summary(id,在册设备,开闸中会话,有效凭证,在线灯亮,"
        "proj_version,ledger_head) VALUES (1,0,0,0,0,0,0)"
    )


# ---- 册面水位：对 INSERT 与 UPDATE 改态都敏感的确定性版本值。
# 行数/最大 id 捕获增删；状态字段用 CASE 映射成数字求和捕获改态
# （REPLACE 方案覆盖不到全部状态枚举，这里显式列全）。
_SESSION_STATE_SQL = (
    "COALESCE(SUM(CASE status WHEN '开闸中' THEN 1 WHEN '握手中' THEN 2 "
    "WHEN '已关闸' THEN 3 WHEN '握手失败' THEN 4 WHEN '已回退' THEN 5 "
    "WHEN '已入网' THEN 6 ELSE 9 END),0)"
)
_DEVICE_STATE_SQL = (
    "COALESCE(SUM(CASE join_state WHEN '待入网' THEN 1 WHEN '已入网' THEN 2 "
    "WHEN '已撤' THEN 3 ELSE 9 END),0)"
)
_CRED_STATE_SQL = (
    "COALESCE(SUM(CASE status WHEN '有效' THEN 1 WHEN '已收回' THEN 2 "
    "WHEN '废标留行' THEN 3 ELSE 9 END),0)"
)
_LAMP_STATE_SQL = (
    "COALESCE(SUM(CASE lamp WHEN '亮' THEN 1 WHEN '闪' THEN 2 WHEN '熄' THEN 5 ELSE 9 END),0)"
)


def ledger_head(conn) -> int:
    total = 0
    for t in ("devices", "join_sessions", "credentials", "handshake_steps",
              "rollback_marks", "online_lamps", "rotate_jobs"):
        row = conn.execute(
            f"SELECT COUNT(*) AS c, COALESCE(MAX(id),0) AS m FROM {t}"
        ).fetchone()
        total += row["c"] * 1_000_003 + row["m"]
    total += conn.execute(f"SELECT {_DEVICE_STATE_SQL} AS s FROM devices").fetchone()["s"] * 7
    total += conn.execute(
        f"SELECT {_SESSION_STATE_SQL} AS s FROM join_sessions").fetchone()["s"] * 11
    total += conn.execute(
        f"SELECT {_CRED_STATE_SQL} AS s FROM credentials").fetchone()["s"] * 13
    total += conn.execute(
        f"SELECT {_LAMP_STATE_SQL} AS s FROM online_lamps").fetchone()["s"] * 17
    # 内容字段长度和：detail/note/时间戳等任意列变更都会推进水位，
    # 避免「只改详情不改状态」被误判为册面未变。
    content_sql = {
        "devices": "name,serial,note",
        "join_sessions": "detail,opened_at,closed_at",
        "credentials": "ssid,issued_at,revoked_at",
        "handshake_steps": "result,detail,at",
        "rollback_marks": "kind,note,at",
        "online_lamps": "updated_at",
        "rotate_jobs": "status,detail,at",
    }
    for i, (t, cols) in enumerate(content_sql.items(), start=1):
        expr = "+".join(f"COALESCE(LENGTH({c}),0)" for c in cols.split(","))
        total += conn.execute(f"SELECT COALESCE(SUM({expr}),0) AS s FROM {t}").fetchone()["s"] * (19 + i)
    return total


def compute_rows(conn, head: int) -> list[dict]:
    rows = []
    for d in conn.execute("SELECT * FROM devices"):
        rows.append(dict(kind="设备", ref_id=d["id"], state=d["join_state"],
                         detail=f"{d['name']}·{d['serial']}", ledger_ver=head))
    for s in conn.execute("SELECT * FROM join_sessions"):
        rows.append(dict(kind="会话", ref_id=s["id"], state=s["status"],
                         detail=f"设备{s['device_id']}·窗{s['window_sec']}s·{s['detail']}",
                         ledger_ver=head))
    for c in conn.execute("SELECT * FROM credentials"):
        rows.append(dict(kind="凭证", ref_id=c["id"], state=c["status"],
                         detail=f"设备{c['device_id']}·v{c['token_ver']}·{c['ssid']}",
                         ledger_ver=head))
    for l in conn.execute("SELECT * FROM online_lamps"):
        rows.append(dict(kind="在线", ref_id=l["device_id"], state=l["lamp"],
                         detail=f"灯·{l['updated_at']}", ledger_ver=head))
    for h in conn.execute("SELECT * FROM handshake_steps"):
        rows.append(dict(kind="握手", ref_id=h["id"], state=h["result"],
                         detail=f"会话{h['session_id']}·步{h['step_no']}", ledger_ver=head))
    for r in conn.execute("SELECT * FROM rotate_jobs"):
        rows.append(dict(kind="轮换", ref_id=r["id"], state=r["status"],
                         detail=f"设备{r['device_id']}·新证{r['new_cred_id']}", ledger_ver=head))
    for rb in conn.execute("SELECT * FROM rollback_marks"):
        rows.append(dict(kind="回退", ref_id=rb["id"], state=rb["kind"],
                         detail=f"会话{rb['session_id']}·{rb['note']}", ledger_ver=head))
    return rows


def compute_summary(rows: list[dict], head: int, version: int) -> dict:
    def cnt(kind, states=None):
        return sum(1 for r in rows if r["kind"] == kind and (states is None or r["state"] in states))
    return {
        "在册设备": cnt("设备", ("待入网", "已入网")),
        "开闸中会话": cnt("会话", ("开闸中", "握手中")),
        "有效凭证": cnt("凭证", ("有效",)),
        "在线灯亮": cnt("在线", ("亮",)),
        "proj_version": version,
        "ledger_head": head,
    }


def _next_seq(conn) -> int:
    row = conn.execute("SELECT COALESCE(MAX(seq),0)+1 AS s FROM vpt_refresh_receipt").fetchone()
    return row["s"]


def _write_receipt(conn, **kw) -> None:
    conn.execute(
        "INSERT INTO vpt_refresh_receipt(seq,result,started_at,finished_at,pin_head,"
        "applied_head,changed_rows,failed_step,drift,detail) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (kw["seq"], kw["result"], kw["started_at"], kw["finished_at"], kw["pin_head"],
         kw["applied_head"], kw["changed_rows"], kw["failed_step"],
         1 if kw.get("drift") else 0, kw["detail"]),
    )


def _capture(conn) -> dict:
    return {
        "meta": dict(conn.execute("SELECT * FROM vpt_proj_meta WHERE id=1").fetchone()),
        "rows": [dict(r) for r in conn.execute(
            "SELECT kind,ref_id,state,detail,ledger_ver FROM vpt_proj_rows")],
        "summary": dict(conn.execute("SELECT * FROM vpt_summary WHERE id=1").fetchone()),
    }


def _restore(conn, anchor: dict) -> None:
    conn.execute("DELETE FROM vpt_proj_rows")
    conn.executemany(
        "INSERT INTO vpt_proj_rows(kind,ref_id,state,detail,ledger_ver) VALUES (?,?,?,?,?)",
        [(r["kind"], r["ref_id"], r["state"], r["detail"], r["ledger_ver"])
         for r in anchor["rows"]],
    )
    m, s = anchor["meta"], anchor["summary"]
    conn.execute(
        "UPDATE vpt_proj_meta SET ledger_head=?,proj_version=?,refreshed_at=?,refreshing=?"
        " WHERE id=1",
        (m["ledger_head"], m["proj_version"], m["refreshed_at"], m["refreshing"]),
    )
    conn.execute(
        "UPDATE vpt_summary SET 在册设备=?,开闸中会话=?,有效凭证=?,在线灯亮=?,"
        "proj_version=?,ledger_head=? WHERE id=1",
        (s["在册设备"], s["开闸中会话"], s["有效凭证"], s["在线灯亮"],
         s["proj_version"], s["ledger_head"]),
    )


def _rewrite(conn, rows, summary, head, version) -> None:
    conn.execute("DELETE FROM vpt_proj_rows")
    conn.executemany(
        "INSERT INTO vpt_proj_rows(kind,ref_id,state,detail,ledger_ver) VALUES (?,?,?,?,?)",
        [(r["kind"], r["ref_id"], r["state"], r["detail"], r["ledger_ver"]) for r in rows],
    )
    conn.execute(
        "UPDATE vpt_summary SET 在册设备=?,开闸中会话=?,有效凭证=?,在线灯亮=?,"
        "proj_version=?,ledger_head=? WHERE id=1",
        (summary["在册设备"], summary["开闸中会话"], summary["有效凭证"],
         summary["在线灯亮"], version, head),
    )
    conn.execute(
        "UPDATE vpt_proj_meta SET ledger_head=?,proj_version=?,refreshed_at=?,refreshing=0"
        " WHERE id=1",
        (head, version, now_iso()),
    )


def refresh_projection(conn, fail_at: str | None = None) -> dict:
    """刷新投影。失败注入 fail_at 仅供 VPT 夹具演示半截回滚，生产传 None。"""
    if fail_at is not None and fail_at not in STEPS:
        raise ValueError(f"未知失败步:{fail_at}")
    ensure_vpt_schema(conn)
    seq = _next_seq(conn)
    started = now_iso()
    pin_head = ledger_head(conn)
    meta = dict(conn.execute("SELECT * FROM vpt_proj_meta WHERE id=1").fetchone())

    if pin_head == meta["ledger_head"] and meta["refreshing"] == 0:
        r = dict(seq=seq, result="册面未变", pin_head=pin_head, applied_head=pin_head,
                 changed_rows=0, failed_step=None, drift=False,
                 started_at=started, finished_at=now_iso(), detail="投影水位已齐，无需重算")
        _write_receipt(conn, **r)
        return r

    anchor = _capture(conn)
    conn.execute("UPDATE vpt_proj_meta SET refreshing=1 WHERE id=1")
    try:
        if fail_at == "设备":
            raise RuntimeError("注入失败@设备")
        rows = compute_rows(conn, pin_head)
        from app.services.fold_reads import stitch
        rows = stitch(conn, rows)
        if fail_at == "摘要":
            # 先物理写半截脏投影行，再炸，验证回滚
            conn.execute("DELETE FROM vpt_proj_rows")
            conn.executemany(
                "INSERT INTO vpt_proj_rows(kind,ref_id,state,detail,ledger_ver)"
                " VALUES (?,?,?,?,?)",
                [(x["kind"], x["ref_id"], x["state"], x["detail"], pin_head) for x in rows],
            )
            raise RuntimeError("注入失败@摘要")
        if fail_at is not None:
            raise RuntimeError(f"注入失败@{fail_at}")
        old_states = {(r["kind"], r["ref_id"]): r["state"]
                      for r in conn.execute("SELECT kind,ref_id,state FROM vpt_proj_rows")}
        version = meta["proj_version"] + 1
        summary = compute_summary(rows, pin_head, version)
        _rewrite(conn, rows, summary, pin_head, version)
        changed = sum(1 for r in rows if old_states.get((r["kind"], r["ref_id"])) != r["state"])
        r = dict(seq=seq, result="刷成功", pin_head=pin_head, applied_head=pin_head,
                 changed_rows=changed, failed_step=None, drift=False,
                 started_at=started, finished_at=now_iso(),
                 detail=f"重算{len(rows)}行·变更{changed}行·版本{version}")
        _write_receipt(conn, **r)
        return r
    except RuntimeError as e:
        _restore(conn, anchor)
        restored = conn.execute(
            "SELECT proj_version FROM vpt_proj_meta WHERE id=1").fetchone()["proj_version"]
        step = str(e).split("@")[-1]
        conn.execute(
            "INSERT INTO vpt_refresh_rollback(receipt_seq,at,failed_step,"
            "restored_proj_version,note) VALUES (?,?,?,?,?)",
            (seq, now_iso(), step, restored, f"半截刷新@{step}已回滚至版本{restored}"),
        )
        r = dict(seq=seq, result="半截回滚", pin_head=pin_head, applied_head=None,
                 changed_rows=0, failed_step=step, drift=False,
                 started_at=started, finished_at=now_iso(),
                 detail=f"在{step}步中断，投影回滚至版本{restored}")
        _write_receipt(conn, **r)
        return r


def lag_marker(conn) -> dict:
    ensure_vpt_schema(conn)
    m = dict(conn.execute("SELECT * FROM vpt_proj_meta WHERE id=1").fetchone())
    head = ledger_head(conn)
    return {
        "滞后": bool(m["refreshing"]) or m["ledger_head"] != head,
        "投影水位": m["ledger_head"],
        "册面水位": head,
        "半截态": bool(m["refreshing"]),
    }


def summary_by_arm(conn, arm: str) -> dict:
    ensure_vpt_schema(conn)
    head = ledger_head(conn)
    if arm == LEDGER:
        rows = compute_rows(conn, head)
        version = conn.execute(
            "SELECT proj_version FROM vpt_proj_meta WHERE id=1").fetchone()["proj_version"]
        card = compute_summary(rows, head, version)
        card["真源"] = "册面现读"
    else:
        card = dict(conn.execute("SELECT * FROM vpt_summary WHERE id=1").fetchone())
        card.pop("id", None)
        card["真源"] = "已落投影"
    card["臂"] = ARM_LABEL[arm]
    card["滞后标"] = lag_marker(conn)
    return card
