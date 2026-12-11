"""
cli.display 测试.

覆盖 format_version_info 的 max_godot 上限分支与项目不兼容标记分支.
"""

from __future__ import annotations

from gdpm.cli.display import format_version_info


def test_format_version_info_includes_max_bound() -> None:
    """给出 max_godot 时输出 <= 上限行."""
    lines = format_version_info(ver="1.2.0", min_godot="4.2", max_godot="4.9")

    joined = "\n".join(lines)
    assert ">=4.2" in joined
    assert "<=4.9" in joined


def test_format_version_info_incompatible_marks_cross() -> None:
    """项目版本不满足约束时打 ✗ 与原因, 不出现兼容标记."""
    lines = format_version_info(
        ver="1.0.0", min_godot="5.0", max_godot="", project_godot="4.7"
    )

    joined = "\n".join(lines)
    assert "✗" in joined
    assert "✓ Compatible" not in joined
