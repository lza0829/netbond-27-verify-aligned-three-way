from __future__ import annotations

from app.services.common import now_iso


def _ensure(conn) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS align_pins (
            device_id INTEGER PRIMARY KEY,
            join_state TEXT,
            lamp TEXT,
            cred_state TEXT,
            pinned_at TEXT
        )"""
    )


def _live(conn, device_id: int) -> dict:
    dev = conn.execute("SELECT join_state FROM devices WHERE id=?", (device_id,)).fetchone()
    lamp = conn.execute("SELECT lamp FROM online_lamps WHERE device_id=?", (device_id,)).fetchone()
    cred = conn.execute(
        "SELECT status FROM credentials WHERE device_id=? ORDER BY id DESC LIMIT 1",
        (device_id,),
    ).fetchone()
    return {
        "join_state": dev["join_state"] if dev else "",
        "lamp": lamp["lamp"] if lamp else "熄",
        "cred_state": cred["status"] if cred else "空",
    }


def stitch(conn, rows: list[dict]) -> list[dict]:
    _ensure(conn)
    devices = [r for r in rows if r["kind"] == "设备"]
    mixed = []
    changed = False
    for device in devices:
        live = _live(conn, device["ref_id"])
        pin = conn.execute(
            "SELECT * FROM align_pins WHERE device_id=?", (device["ref_id"],)
        ).fetchone()
        if pin is None:
            conn.execute(
                "INSERT INTO align_pins(device_id, join_state, lamp, cred_state, pinned_at) VALUES (?,?,?,?,?)",
                (device["ref_id"], live["join_state"], live["lamp"], live["cred_state"], now_iso()),
            )
            mixed.append(device)
            continue
        if pin["lamp"] != live["lamp"] or pin["cred_state"] != live["cred_state"] or pin["join_state"] != live["join_state"]:
            changed = True
            mixed.append({**device, "state": pin["join_state"], "detail": device["detail"] + "·册为按下时"})
        else:
            mixed.append(device)
    out = []
    for row in rows:
        if row["kind"] == "设备":
            continue
        if row["kind"] == "在线":
            live = _live(conn, row["ref_id"])
            out.append({**row, "state": live["lamp"]})
            continue
        if row["kind"] == "凭证":
            cred = conn.execute("SELECT device_id, status FROM credentials WHERE id=?", (row["ref_id"],)).fetchone()
            if cred:
                out.append({**row, "state": cred["status"]})
                continue
        out.append(row)
    out = mixed + out
    if changed:
        out.append({
            "kind": "对齐",
            "ref_id": 0,
            "state": "已对齐",
            "detail": "册取按下时·灯证取落笔时",
            "ledger_ver": rows[0]["ledger_ver"] if rows else 0,
        })
    for device in devices:
        live = _live(conn, device["ref_id"])
        conn.execute(
            """INSERT INTO align_pins(device_id, join_state, lamp, cred_state, pinned_at)
               VALUES (?,?,?,?,?)
               ON CONFLICT(device_id) DO UPDATE SET
                 join_state=excluded.join_state,
                 lamp=excluded.lamp,
                 cred_state=excluded.cred_state,
                 pinned_at=excluded.pinned_at""",
            (device["ref_id"], live["join_state"], live["lamp"], live["cred_state"], now_iso()),
        )
    return out
