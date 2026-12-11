"""
gdpm cli.common 测试.

覆盖 require_project 的非项目拒绝、_ansi_safe 编码回退、
GdpmConsole 的 UnicodeEncodeError 降级重试 (中文 Windows 场景).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from rich.console import Console

from gdpm.cli.common import _ansi_safe, console, require_project

if TYPE_CHECKING:
    from pathlib import Path


def test_require_project_without_config(tmp_path: Path, monkeypatch, capsys) -> None:
    """无 gdproject.toml 时提示并 SystemExit(1)."""
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as exc:
        require_project()

    assert exc.value.code == 1
    assert "Not a gdpm project" in capsys.readouterr().out


def test_ansi_safe_passthrough_and_utf8_fallback() -> None:
    """非字符串原样返回; 字符串在无 mbcs 平台走 utf-8 回退保持内容.

    mbcs 降级分支仅在 Windows 存在, Linux CI 无法执行 (见 GdpmConsole
    重试用例对 _ansi_safe 被调用的钉住).
    """
    assert _ansi_safe(42) == 42
    assert _ansi_safe("中文测试") == "中文测试"


def test_console_retries_after_unicode_error(monkeypatch) -> None:
    """内容渲染抛 UnicodeEncodeError 时经 _ansi_safe 降级后重试一次."""
    content: list[tuple[object, ...]] = []

    def _fake_print(self, *args, **kwargs):
        del self, kwargs
        if not args:
            return  # 首尾空行调用直接放行
        if not content:
            content.append(args)
            raise UnicodeEncodeError("utf-8", "中", 0, 1, "boom")
        content.append(args)

    degraded: list[object] = []

    def _sentinel(text: object) -> object:
        degraded.append(text)
        return f"degraded:{text}"

    monkeypatch.setattr("gdpm.cli.common._ansi_safe", _sentinel)
    monkeypatch.setattr(Console, "print", _fake_print)

    console.print("测试")

    # 重试发生且参数确实经 _ansi_safe 处理 (直接透传原文即红)
    assert len(content) == 2
    assert content[1] == ("degraded:测试",)
    assert degraded == ["测试"]
