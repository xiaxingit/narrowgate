#!/usr/bin/env python3
"""OpenWatch 多来源公开账号监控入口。"""

import argparse
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

import mifengs_monitor
import mangeyun_wechat_monitor
import wechat_monitor
import openwatch_control
import xhs_monitor
import weibo_monitor
import douyin_monitor
import taoguba_monitor
import platform_llm


BASE_DIR = Path(__file__).resolve().parent


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenWatch 公开账号更新监控")
    parser.add_argument("source", nargs="?", choices=["ths", "mifengs", "wechat", "mangeyun-wechat", "xhs", "weibo", "douyin", "taoguba", "llm", "control"], help="监控来源、平台配置或控制入口")
    parser.add_argument("source_args", nargs=argparse.REMAINDER, help="传递给来源命令的参数")
    args = parser.parse_args(argv)

    if args.source is None:
        parser.print_help()
        return 0
    if args.source == "mifengs":
        return mifengs_monitor.main(args.source_args)
    if args.source == "wechat":
        return wechat_monitor.main(args.source_args)
    if args.source == "mangeyun-wechat":
        return mangeyun_wechat_monitor.main(args.source_args)
    if args.source == "xhs":
        return xhs_monitor.main(args.source_args)
    if args.source == "weibo":
        return weibo_monitor.main(args.source_args)
    if args.source == "douyin":
        return douyin_monitor.main(args.source_args)
    if args.source == "taoguba":
        return taoguba_monitor.main(args.source_args)
    if args.source == "llm":
        return platform_llm.main(args.source_args)
    if args.source == "control":
        return openwatch_control.main(args.source_args)

    result = subprocess.run([sys.executable, str(BASE_DIR / "ths_monitor.py"), *args.source_args], check=False)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
