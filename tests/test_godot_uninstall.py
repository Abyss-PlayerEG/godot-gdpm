"""
gdpm godot uninstall 命令测试.

整函数此前零覆盖: 覆盖正常删除、未安装拒绝、-cs 标志与版本内嵌
-csharp/-mono 两种后缀识别 (目录名带 -csharp 后缀).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from click.testing import CliRunner

from gdpm.cli.commands.godot.install import godot_uninstall

if TYPE_CHECKING:
    from pathlib import Path


def _patch_engines(monkeypatch, tmp_path: Path) -> Path:
    """引擎目录打桩到 tmp, 返回该目录."""
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.install.get_engines_dir", lambda: tmp_path
    )
    return tmp_path


def _make_installed(tmp_path: Path, dirname: str) -> Path:
    """在引擎目录下伪造一个已安装版本目录."""
    ver_dir = tmp_path / dirname
    ver_dir.mkdir(parents=True)
    (ver_dir / "godot.bin").write_bytes(b"bin")
    return ver_dir


def test_uninstall_removes_version_dir(monkeypatch, tmp_path) -> None:
    """按版本号删除已安装目录并给出确认输出."""
    engines = _patch_engines(monkeypatch, tmp_path)
    ver_dir = _make_installed(engines, "4.7-stable")

    result = CliRunner().invoke(godot_uninstall, ["4.7"])

    assert result.exit_code == 0, result.output
    assert "Uninstalled Godot 4.7-stable" in result.output
    assert not ver_dir.exists()


def test_uninstall_not_installed_errors(monkeypatch, tmp_path) -> None:
    """目标版本未安装时报错且不产生任何目录操作."""
    engines = _patch_engines(monkeypatch, tmp_path)

    result = CliRunner().invoke(godot_uninstall, ["4.7"])

    assert result.exit_code == 0, result.output
    assert "Godot 4.7-stable is not installed" in result.output
    assert list(engines.iterdir()) == []


def test_uninstall_csharp_flag_uses_suffix_dir(monkeypatch, tmp_path) -> None:
    """-cs 标志: 删除带 -csharp 后缀的目录, 不误删普通目录."""
    engines = _patch_engines(monkeypatch, tmp_path)
    csharp_dir = _make_installed(engines, "4.7-stable-csharp")
    plain_dir = _make_installed(engines, "4.7-stable")

    result = CliRunner().invoke(godot_uninstall, ["4.7", "-cs"])

    assert result.exit_code == 0, result.output
    assert "Uninstalled Godot 4.7-stable-csharp" in result.output
    assert not csharp_dir.exists()
    assert plain_dir.exists()


def test_uninstall_csharp_embedded_in_version(monkeypatch, tmp_path) -> None:
    """版本串内嵌 -csharp/-mono: 剥离后缀并定位 -csharp 目录."""
    engines = _patch_engines(monkeypatch, tmp_path)
    csharp_dir = _make_installed(engines, "4.7-stable-csharp")

    result = CliRunner().invoke(godot_uninstall, ["4.7-csharp"])

    assert result.exit_code == 0, result.output
    assert "Uninstalled Godot 4.7-stable-csharp" in result.output
    assert not csharp_dir.exists()
