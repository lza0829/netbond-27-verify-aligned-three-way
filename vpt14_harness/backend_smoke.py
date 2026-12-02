"""VPT-14 后端 API 冒烟：直调 FastAPI 路由处理函数 + 真实 SQLite 事务。

不依赖 httpx/TestClient：端点本身是普通函数，直接调用即覆盖其全部逻辑，
另用 app.routes 断言 URL 前缀与方法已正确注册。

    /tmp/vpt-venv/bin/python -I backend_smoke.py
覆盖：初始刷新 -> 改会话未刷/改凭证未刷 -> 双臂对拍分叉 -> 刷新纠偏 ->
      半截失败回滚（全步骤）-> 册面未变回执 -> 灯证分账 -> 滞后标 -> 全旁读。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="vpt14-api-")
os.environ["NETBOND_DB"] = str(Path(_tmp) / "api.db")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.main import app  # noqa: E402
from app.routers import vpt, sessions as sessions_r, credentials as creds_r, devices as devices_r  # noqa: E402
from app.db import db  # noqa: E402
from app.services.common import now_iso  # noqa: E402

checks = 0


def ok(cond: bool, msg: str = "") -> None:
    global checks
    assert cond, msg or f"断言失败(#{checks + 1})"
    checks += 1


# 路由注册断言（前缀 /api/VPT-14，方法齐全）
paths = {getattr(r, "path", ""): sorted(getattr(r, "methods", []) or []) for r in app.routes}
for p, method in (
    ("/api/VPT-14/核读廊/听册面", "GET"),
    ("/api/VPT-14/核读廊/听投影", "GET"),
    ("/api/VPT-14/核读廊/双臂对拍", "GET"),
    ("/api/VPT-14/投影/刷新", "POST"),
    ("/api/VPT-14/投影/滞后标", "GET"),
    ("/api/VPT-14/投影/回执", "GET"),
    ("/api/VPT-14/投影/回退痕", "GET"),
):
    ok(p in paths and method in paths[p], f"路由未注册: {method} {p} -> {paths.get(p)}")

# 1. 初始滞后
lag0 = vpt.lag()
ok(lag0["夹具编号"] == "VPT-14" and lag0["滞后"] is True, "初始应标滞后")

# 2. 首次刷新成功
r1 = vpt.refresh(vpt.RefreshIn())
ok(r1["result"] == "刷成功", r1)
ok(vpt.lag()["滞后"] is False, "刷新齐平后不应滞后")

# 3. 册面未变回执
r_idle = vpt.refresh(vpt.RefreshIn())
ok(r_idle["result"] == "册面未变", "无变更应回 册面未变")

# 4. 走真实真源路由：开闸 + 下凭证，但不刷投影
devices = devices_r.list_devices()
d = next(x for x in devices if x["join_state"] == "待入网")
sess = sessions_r.open_session(sessions_r.OpenIn(device_id=d["id"]))
sid = sess["id"]
cred = creds_r.issue_cred(
    creds_r.IssueIn(device_id=d["id"], session_id=sid, ssid="smoke"))
cid = cred["id"]
ok(vpt.lag()["滞后"] is True, "真源变更未刷应标滞后")

# 5. 双臂对拍：新实体只在册面，投影无行 -> 分叉相反
dual = vpt.dual_arm()
ok(dual["夹具编号"] == "VPT-14", "对拍须带 VPT-14 编号")
subjects = {a["对象"] for a in dual["真源分叉断言"]}
ok(f"会话{sid}" in subjects and f"凭证{cid}" in subjects, "新实体须进入分叉断言")
fork = next(a for a in dual["真源分叉断言"] if a["对象"] == f"凭证{cid}")
ok(fork["听册面结论"] == "有效" and fork["听投影结论"] == "投影无行", "两臂结论须相反")

card_l = vpt.read_ledger_arm()["摘要卡片"]
card_p = vpt.read_projection_arm()["摘要卡片"]
ok(card_l["真源"] == "册面现读" and card_p["真源"] == "已落投影")
ok(card_l["开闸中会话"] != card_p["开闸中会话"]
   or card_l["有效凭证"] != card_p["有效凭证"], "两臂摘要须各跟各源")

# 6. 改凭证态未刷（模拟运维直改真源）
with db() as conn:
    conn.execute("UPDATE credentials SET status='已收回', revoked_at=? WHERE id=?",
                 (now_iso(), cid))
fork2 = next(a for a in vpt.dual_arm()["真源分叉断言"] if a["对象"] == f"凭证{cid}")
ok(fork2["听册面结论"] == "已收回", "听册面臂须读到改后态")
ok(fork2["听投影结论"] == "投影无行", "听投影臂仍钉旧投影（无行）")

# 7. 刷新纠偏，两臂收敛
r2 = vpt.refresh(vpt.RefreshIn())
ok(r2["result"] == "刷成功", r2)
dual3 = vpt.dual_arm()
ok(all(a["对象"] != f"凭证{cid}" for a in dual3["真源分叉断言"]), "刷新后凭证应收敛")
ok(vpt.lag()["滞后"] is False)

# 8. 半截失败：全步骤注入，必须回滚不留脏、半截态清除
for step in ("设备", "会话", "凭证", "在线", "握手", "轮换", "回退", "摘要"):
    with db() as conn:
        conn.execute("UPDATE join_sessions SET detail=? WHERE id=?", (f"烟幕{step}", sid))
    before = vpt.read_projection_arm()["投影行"]
    rb = vpt.refresh(vpt.RefreshIn(fail_at=step))
    ok(rb["result"] == "半截回滚" and rb["failed_step"] == step, rb)
    ok(vpt.read_projection_arm()["投影行"] == before, f"{step}步失败后投影须回刷新前")
    ok(vpt.lag()["半截态"] is False, "回滚后半截态须清除")

trail = vpt.rollback_trail()
ok(len(trail) == 8, f"应有8条刷新回退痕，实际{len(trail)}")
receipts = vpt.receipts()
ok({"刷成功", "册面未变", "半截回滚"} <= {r["result"] for r in receipts}, "回执三态须齐")

# 9. 灯证分账：拨灯不进投影真源分叉，只在在线灯旁读单列
with db() as conn:
    conn.execute("INSERT INTO online_lamps(device_id,lamp,updated_at) VALUES (?,?,?)",
                 (d["id"], "闪", now_iso()))
dual4 = vpt.dual_arm()
ok(all("在线" not in a["对象"] and "灯" not in a["对象"]
       for a in dual4["真源分叉断言"]), "灯证不得混账进投影真源")
lamp_side = vpt.read_ledger_arm()["在线灯旁读"]
ok(any(r["device_id"] == d["id"] and r["lamp"] == "闪" for r in lamp_side), "在线灯旁读须走到")

# 10. 全旁读 + 摘要与册面现读同屏
bundle = vpt.read_ledger_arm()
for key in ("摘要卡片", "册面现读", "配网闸旁读", "凭证匣旁读", "在线灯旁读",
            "握手轨旁读", "轮换口旁读", "回退痕旁读", "滞后标", "刷新回执", "投影行"):
    ok(key in bundle, f"缺旁证 {key}")
ok(bundle["回退痕旁读"]["真源回退痕"] is not None
   and isinstance(bundle["回退痕旁读"]["刷新回退痕"], list), "回退痕两账须分列")

# 11. 真源保护：刷新后真源行数/状态未被投影反向改写
with db() as conn:
    c_now = conn.execute("SELECT status FROM credentials WHERE id=?", (cid,)).fetchone()["status"]
ok(c_now == "已收回", "听投影刷新不得静默把凭证改回有效")

print(f"\n后端 API 冒烟通过：{checks} 条断言，库位于 {_tmp}")
