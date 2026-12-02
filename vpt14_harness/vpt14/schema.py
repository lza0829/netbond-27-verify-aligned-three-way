"""册面（真源）与读侧投影的建表脚本。

册面表结构与 backend/app/db.py 完全一致（同一份 SQLite schema），
投影表是 VPT-14 新增的读侧资产，命名统一加 vpt_ 前缀，避免与真源混账。
"""
from __future__ import annotations

import sqlite3

# 与 backend/app/db.py::init_schema 保持同构（字段名、默认值、外键一致）
LEDGER_SCHEMA = """
CREATE TABLE devices (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  serial TEXT NOT NULL UNIQUE,
  join_state TEXT NOT NULL DEFAULT '待入网',
  note TEXT
);
CREATE TABLE join_sessions (
  id INTEGER PRIMARY KEY,
  device_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT '开闸中',
  window_sec INTEGER NOT NULL DEFAULT 120,
  opened_at TEXT NOT NULL,
  closed_at TEXT,
  detail TEXT,
  FOREIGN KEY(device_id) REFERENCES devices(id)
);
CREATE TABLE credentials (
  id INTEGER PRIMARY KEY,
  device_id INTEGER NOT NULL,
  session_id INTEGER,
  ssid TEXT NOT NULL,
  token_ver INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT '有效',
  issued_at TEXT NOT NULL,
  revoked_at TEXT,
  FOREIGN KEY(device_id) REFERENCES devices(id),
  FOREIGN KEY(session_id) REFERENCES join_sessions(id)
);
CREATE TABLE handshake_steps (
  id INTEGER PRIMARY KEY,
  session_id INTEGER NOT NULL,
  step_no INTEGER NOT NULL,
  result TEXT NOT NULL,
  at TEXT NOT NULL,
  detail TEXT,
  FOREIGN KEY(session_id) REFERENCES join_sessions(id)
);
CREATE TABLE rollback_marks (
  id INTEGER PRIMARY KEY,
  session_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  at TEXT NOT NULL,
  note TEXT,
  FOREIGN KEY(session_id) REFERENCES join_sessions(id)
);
CREATE TABLE online_lamps (
  id INTEGER PRIMARY KEY,
  device_id INTEGER NOT NULL UNIQUE,
  lamp TEXT NOT NULL DEFAULT '熄',
  updated_at TEXT NOT NULL,
  FOREIGN KEY(device_id) REFERENCES devices(id)
);
CREATE TABLE rotate_jobs (
  id INTEGER PRIMARY KEY,
  device_id INTEGER NOT NULL,
  old_cred_id INTEGER,
  new_cred_id INTEGER,
  status TEXT NOT NULL DEFAULT '在途',
  at TEXT NOT NULL,
  detail TEXT,
  FOREIGN KEY(device_id) REFERENCES devices(id)
);
CREATE TABLE join_rules (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  window_sec INTEGER NOT NULL DEFAULT 120,
  contend TEXT NOT NULL DEFAULT '互斥拒开',
  rollback_default TEXT NOT NULL DEFAULT '收回凭证',
  rotate_policy TEXT NOT NULL DEFAULT '旧证即废'
);
-- 册面版本水位：任何真源写入（INSERT/UPDATE）都 +1，
-- 与行 id 解耦——改态是 UPDATE，不产生新 id，但仍必须推进水位。
CREATE TABLE ledger_meta (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  version INTEGER NOT NULL DEFAULT 0
);
"""

# 读侧投影资产
PROJECTION_SCHEMA = """
-- 投影版本水位：每次成功刷新推进；半截失败回滚后水位不动
CREATE TABLE vpt_proj_meta (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  ledger_head INTEGER NOT NULL DEFAULT 0,   -- 本次投影基于的册面水位
  proj_version INTEGER NOT NULL DEFAULT 0,  -- 投影自身版本（成功刷新才 +1）
  refreshed_at TEXT,
  refreshing INTEGER NOT NULL DEFAULT 0     -- 1=刷新在途（半截态标记）
);

-- 实体投影行：kind ∈ 会话/凭证/设备/在线/握手/轮换/回退
CREATE TABLE vpt_proj_rows (
  kind TEXT NOT NULL,
  ref_id INTEGER NOT NULL,
  state TEXT NOT NULL,        -- 投影算出的态（如 开闸中/有效/亮）
  detail TEXT NOT NULL,
  ledger_ver INTEGER NOT NULL,
  PRIMARY KEY (kind, ref_id)
);

-- 摘要卡片：由投影行算出，不直接查册面
CREATE TABLE vpt_summary (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  在册设备 INTEGER NOT NULL,
  开闸中会话 INTEGER NOT NULL,
  有效凭证 INTEGER NOT NULL,
  在线灯亮 INTEGER NOT NULL,
  proj_version INTEGER NOT NULL,
  ledger_head INTEGER NOT NULL
);

-- 刷新回执：区分 刷成功 / 册面未变 / 半截回滚
CREATE TABLE vpt_refresh_receipt (
  id INTEGER PRIMARY KEY,
  seq INTEGER NOT NULL,
  result TEXT NOT NULL,       -- 刷成功 | 册面未变 | 半截回滚
  started_at TEXT NOT NULL,
  finished_at TEXT,
  pin_head INTEGER NOT NULL,  -- 进入刷新时钉住的册面水位
  applied_head INTEGER,       -- 实际对齐到的水位
  changed_rows INTEGER NOT NULL DEFAULT 0,
  failed_step TEXT,
  detail TEXT NOT NULL
);

-- 读侧回退痕：半截刷新回滚的旁证（与真源 rollback_marks 分账）
CREATE TABLE vpt_refresh_rollback (
  id INTEGER PRIMARY KEY,
  receipt_seq INTEGER NOT NULL,
  at TEXT NOT NULL,
  failed_step TEXT NOT NULL,
  restored_proj_version INTEGER NOT NULL,
  note TEXT NOT NULL
);
"""


def init_all(conn: sqlite3.Connection) -> None:
    conn.executescript(LEDGER_SCHEMA)
    conn.executescript(PROJECTION_SCHEMA)
    conn.execute(
        "INSERT INTO vpt_proj_meta(id, ledger_head, proj_version, refreshing) VALUES (1,0,0,0)"
    )
    conn.execute(
        "INSERT INTO vpt_summary(id,在册设备,开闸中会话,有效凭证,在线灯亮,proj_version,ledger_head)"
        " VALUES (1,0,0,0,0,0,0)"
    )
    conn.execute(
        "INSERT INTO join_rules(id, window_sec, contend, rollback_default, rotate_policy)"
        " VALUES (1,120,'互斥拒开','收回凭证','旧证即废')"
    )
    conn.execute("INSERT INTO ledger_meta(id, version) VALUES (1,0)")
