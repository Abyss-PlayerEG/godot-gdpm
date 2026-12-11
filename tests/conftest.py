"""
pytest 全局配置.

- COLUMNS 固定: Rich 按终端宽度折行, 长子串断言会随宽度漂移. 这里在
  conftest 导入期 (早于测试模块 import gdpm 代码) 把环境钉在 120 列,
  使模块级 Console 构造时即读到稳定宽度 —— 无论外部是否已导出 COLUMNS,
  也无论 Rich 是构造期缓存宽度还是渲染期读环境. pytest 为独立子进程,
  进程内保持该值, 无需还原.
"""

from __future__ import annotations

import os

os.environ["COLUMNS"] = "120"
