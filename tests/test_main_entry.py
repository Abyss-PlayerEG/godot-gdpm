"""
gdpm 包入口冒烟测试.

python -m gdpm 与 gdpm 命令等效: 子进程执行 --version 验证入口可用
(包来自本仓库 venv 的可编辑安装, 环境即隔离边界).
"""

from __future__ import annotations

import re
import subprocess
import sys

from gdpm import __version__


def test_module_entry_reports_version() -> None:
    """python -m gdpm --version 退出 0 且展示当前版本的基础版本号."""
    result = subprocess.run(
        [sys.executable, "-m", "gdpm", "--version"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    # 与 app 的展示口径一致: 预发布后缀剥离为 [tag] 单独展示
    base = re.sub(r"(\.dev\d+|[a-z]\d+|rc\d+)$", "", __version__)
    assert result.stdout.startswith(f"gdpm v{base}")
