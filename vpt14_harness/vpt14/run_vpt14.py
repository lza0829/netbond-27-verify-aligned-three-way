"""VPT-14 结案运行器：顺序跑 8 个夹具，落证据、出总报告。

用法（隔离模式，符合 -I 要求）：
    python3 -I -m vpt14.run_vpt14            # 仅跑断言
    python3 -I -m vpt14.run_vpt14 --evidence # 同时把每夹具证据写到 evidence/
任一夹具断言失败：进程退出码 1（CI 可直接挂）。
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

from .fixtures import (
    fxt_01_projection_lag,
    fxt_02_session_unrefreshed,
    fxt_03_cred_unrefreshed,
    fxt_04_concurrent_refresh,
    fxt_05_half_refresh_rollback,
    fxt_06_ledger_arm_catchup,
    fxt_07_no_silent_ledger_write,
    fxt_08_lamp_separation,
)
from .world import validate_evidence, write_evidence

FIXTURES = [
    ("VPT-14-01", fxt_01_projection_lag, "投影滞后夹具制造"),
    ("VPT-14-02", fxt_02_session_unrefreshed, "改会话态未刷"),
    ("VPT-14-03", fxt_03_cred_unrefreshed, "改凭证态未刷"),
    ("VPT-14-04", fxt_04_concurrent_refresh, "刷新与开闸并发半截"),
    ("VPT-14-05", fxt_05_half_refresh_rollback, "半截刷新回滚"),
    ("VPT-14-06", fxt_06_ledger_arm_catchup, "听册面刷新后纠投影"),
    ("VPT-14-07", fxt_07_no_silent_ledger_write, "听投影不得静默改册面"),
    ("VPT-14-08", fxt_08_lamp_separation, "灯证权威分账与全旁读"),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VPT-14 核读投影真源夹具")
    parser.add_argument("--evidence", action="store_true", help="写出每夹具 JSON 旁证")
    parser.add_argument("--out", default=None, help="证据目录")
    args = parser.parse_args(argv)

    out_dir = Path(args.out) if args.out else Path(__file__).resolve().parent.parent / "evidence"
    report: list[dict] = []
    failures = 0

    for code, mod, title in FIXTURES:
        try:
            result = mod.run()
            # 每个夹具返回前再做一次统一证据校验，缺 VPT 旁证即打回
            problems = validate_evidence(result["bundle"])
            if problems:
                raise AssertionError(f"证据过闸失败: {problems}")
            if args.evidence:
                p = write_evidence(out_dir / f"{code}.json", result["bundle"])
            else:
                p = None
            report.append({"编号": code, "题名": title, "结果": result["结果"],
                           "断言": result.get("断言数"), "证据": str(p) if p else "仅内存"})
            print(f"[通过] {code} {title}（断言 {result.get('断言数')}）")
        except Exception:  # noqa: BLE001 - 结案器需要兜住全部异常并继续跑其余夹具
            failures += 1
            traceback.print_exc()
            report.append({"编号": code, "题名": title, "结果": "失败"})
            print(f"[失败] {code} {title}")

    summary = {
        "夹具编号": "VPT-14",
        "总数": len(FIXTURES),
        "通过": len(FIXTURES) - failures,
        "失败": failures,
        "明细": report,
    }
    if args.evidence:
        write_evidence(out_dir / "_report.json", summary)
    print("\n=== VPT-14 结案 ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
