"""
命令行（仓库根目录，PowerShell 示例）：
  Set-Location <仓库根>
  python -m exp2.baseline init
  python -m exp2.baseline init --quiet
  python -m exp2.baseline init --in-process
  python -m exp2.baseline validate 1
  python -m exp2.baseline run                    # 无参数：交互式选批次与 Case
  python -m exp2.baseline run --batches 1 --cases all
"""

from __future__ import annotations

import argparse
import sys


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "run":
        from .run_baseline_test import main as run_main

        run_main(sys.argv[2:])
        return

    parser = argparse.ArgumentParser(prog="python -m exp2.baseline")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="将 Directus 重置为 exp2 共享初始数据")
    p_init.add_argument(
        "--quiet",
        action="store_true",
        help="子进程模式下不打印 init_directus_forms 的标准输出",
    )
    p_init.add_argument(
        "--in-process",
        action="store_true",
        help="在同进程调用 init_directus_forms.run()（仍会打印其日志）",
    )

    p_val = sub.add_parser("validate", help="对照 expectations/caseN.json 验证当前库表")
    p_val.add_argument("case_id", type=int, choices=(1, 2, 3))
    p_val.add_argument(
        "--expectations-dir",
        type=str,
        default=None,
        help="预期 JSON 目录，默认为本包下 expectations/",
    )

    args = parser.parse_args()

    if args.command == "init":
        if args.in_process:
            from .initializer import initialize_directus_in_process

            initialize_directus_in_process()
            return
        from .initializer import InitializerError, initialize_directus

        try:
            initialize_directus(capture_output=args.quiet)
        except InitializerError as e:
            print(str(e), file=sys.stderr)
            sys.exit(1)
        return

    from pathlib import Path

    from .validator import validate_case

    exp_dir = Path(args.expectations_dir) if args.expectations_dir else None
    r = validate_case(args.case_id, expectations_dir=exp_dir)
    print(str(r))
    sys.exit(0 if r.passed else 1)


if __name__ == "__main__":
    main()
