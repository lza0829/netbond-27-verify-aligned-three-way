#!/usr/bin/env python3
"""VPT-14 顶层运行器（兼容 python3 -I 隔离模式）。

    python3 -I run_vpt14.py             # 跑全部夹具断言
    python3 -I run_vpt14.py --evidence  # 另写 evidence/ 旁证
脚本模式下解释器会把本文件目录置于 sys.path[0]，因此 -I 也能找到 vpt14 包。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from vpt14.run_vpt14 import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
