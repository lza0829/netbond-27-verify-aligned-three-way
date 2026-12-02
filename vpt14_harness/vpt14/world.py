"""隔离世界工厂 + VPT 证据校验。

每个夹具拿到一个全新临时库（不碰仓库 data/、不碰下载目录），
跑完即弃；证据落 evidence/ 供结案复核。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .gallery import Gallery, LEDGER, PROJECTION, dual_arm_bundle
from .ledger import Ledger
from .projection import Projection
from .refresh import RefreshEngine
from .schema import init_all


class World:
    def __init__(self, db_path: str | Path = ":memory:"):
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        init_all(self.conn)
        self.ledger = Ledger(self.conn)
        self.proj = Projection(self.conn)
        self.engine = RefreshEngine(self.conn, self.ledger, self.proj)
        self.g_ledger = Gallery(self.conn, self.ledger, self.proj, LEDGER)
        self.g_proj = Gallery(self.conn, self.ledger, self.proj, PROJECTION)

    def seed_basic(self) -> dict:
        """铺一个最小可拧花世界：2 设备 + 1 开闸会话 + 1 有效凭证。"""
        d1 = self.ledger.add_device("廊灯-A1", "NB-1001", "客厅边缘灯")
        d2 = self.ledger.add_device("温感-B2", "NB-1002", "过道温感")
        sid = self.ledger.open_session(d1)
        cid = self.ledger.issue_cred(d1, sid)
        self.ledger.set_lamp(d1, "熄")
        return {"d1": d1, "d2": d2, "sid": sid, "cid": cid}

    def dual_bundle(self) -> dict:
        return dual_arm_bundle(self.conn, self.ledger, self.proj)

    def close(self) -> None:
        self.conn.close()


# ---- 证据校验：缺 VPT 旁证即打回 ---------------------------------------
REQUIRED_TOP = ("夹具编号", "听册面臂", "听投影臂", "真源分叉断言")
REQUIRED_BUNDLE = (
    "摘要卡片", "册面现读", "配网闸旁读", "凭证匣旁读", "在线灯旁读",
    "握手轨旁读", "轮换口旁读", "回退痕旁读", "滞后标", "投影指纹", "刷新回执",
)


def validate_evidence(bundle: dict) -> list[str]:
    """返回违规清单；空清单才算过闸。摘要卡片单独出现不算数。"""
    problems: list[str] = []
    if bundle.get("夹具编号") != "VPT-14":
        problems.append("缺 VPT-14 编号旁证")
    for key in REQUIRED_TOP:
        if key not in bundle:
            problems.append(f"缺顶层旁证:{key}")
    for arm_key in ("听册面臂", "听投影臂"):
        arm = bundle.get(arm_key, {})
        for key in REQUIRED_BUNDLE:
            if key not in arm:
                problems.append(f"{arm_key}缺旁证:{key}")
        # 摘要卡片必须与册面现读同屏，禁止只交数字皮
        if "摘要卡片" in arm and "册面现读" not in arm:
            problems.append(f"{arm_key}只有摘要数字皮，缺册面现读同屏")
        # 滞后标不得用册面现读顶替，二者必须并存且字段独立
        if "滞后标" in arm and "册面现读" in arm:
            if arm["滞后标"].get("投影水位") == arm["册面现读"].get("水位") and \
                    arm["滞后标"].get("滞后"):
                problems.append(f"{arm_key}滞后标与册面现读互相顶替")
    return problems


def write_evidence(path: str | Path, bundle: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
