"""VPT-14 核读投影真源夹具（自包含、仅标准库）。

术语对照（题目黑话 -> 本仓实体）
- 册面/核读真源 : devices / join_sessions / credentials / handshake_steps /
                   rollback_marks / online_lamps / rotate_jobs 等真源表
- 核读廊        : 读侧，对外核读入口；投影表 vpt_proj_* 与摘要 vpt_summary
- 配网闸        : join_sessions（开闸/关闸）
- 凭证匣        : credentials
- 在线灯        : online_lamps（灯证权威，另题，不与投影真源混账）
- 握手轨        : handshake_steps；轮换口 : rotate_jobs
- 回退痕        : rollback_marks（真源）+ vpt_refresh_rollback（刷新回退痕，读侧）

站规硬钉：册面与投影拧花时，对外核读只能钉一个真源（LEDGER 或 PROJECTION），
两臂对同一「人为不一致」的对外结论必须相反且可复核。
"""

VPT_ID = "VPT-14"
