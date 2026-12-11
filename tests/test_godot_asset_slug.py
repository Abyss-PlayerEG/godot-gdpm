"""
godot 下载资产选择测试 (cli.commands.godot.common).

覆盖 get_engines_dir 的 home 拼装与自动创建、_official_asset 的版本
兜底 (major 非法回退 4, minor 缺失/非法回退 0) 以及 Darwin major<4
的 mono/universal 两态 slug; 平台与 home 全部打桩, 不碰真实环境.
"""

from __future__ import annotations

from pathlib import Path

from gdpm.cli.commands.godot.common import _official_asset, get_engines_dir


def _patch_platform(monkeypatch, system: str, machine: str) -> None:
    """打桩平台标识, 避免真实系统影响资产选择."""
    monkeypatch.setattr("platform.system", lambda: system)
    monkeypatch.setattr("platform.machine", lambda: machine)


def test_get_engines_dir_created_under_home(tmp_path: Path, monkeypatch) -> None:
    """引擎目录固定为 ~/.gdpm/engines, 首次调用即创建."""
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))

    engines_dir = get_engines_dir()

    assert engines_dir == tmp_path / ".gdpm" / "engines"
    assert engines_dir.is_dir()


def test_major_invalid_falls_back_to_4(monkeypatch) -> None:
    """major 解析失败时回退默认 4, 走 4.x 的 linux 资产而非 3.x 的 x11."""
    _patch_platform(monkeypatch, "Linux", "x86_64")

    slug, platform_id = _official_asset("bad.1")

    assert slug == "linux.x86_64.zip"
    assert platform_id == "linux.64"


def test_missing_minor_falls_back_to_0(monkeypatch) -> None:
    """版本缺 minor 段时回退 0, 不抛 IndexError."""
    _patch_platform(monkeypatch, "Darwin", "x86_64")

    slug, platform_id = _official_asset("4")

    assert slug == "macos.universal.zip"
    assert platform_id == "macos.universal"


def test_invalid_minor_falls_back_to_0(monkeypatch) -> None:
    """minor 解析失败时回退 0, 不抛 ValueError."""
    _patch_platform(monkeypatch, "Darwin", "x86_64")

    slug, platform_id = _official_asset("4.bad")

    assert slug == "macos.universal.zip"
    assert platform_id == "macos.universal"


def test_darwin_pre4_uses_osx_universal_slug(monkeypatch) -> None:
    """Darwin major<4 的非 C# 资产是 3.x 命名的 osx.universal.zip."""
    _patch_platform(monkeypatch, "Darwin", "x86_64")

    slug, platform_id = _official_asset("3.6.2")

    assert slug == "osx.universal.zip"
    assert platform_id == "macos.universal"


def test_darwin_pre4_uses_mono_osx_universal_slug(monkeypatch) -> None:
    """Darwin major<4 的 C# 资产是 mono_osx.universal.zip."""
    _patch_platform(monkeypatch, "Darwin", "x86_64")

    slug, platform_id = _official_asset("3.6.2", csharp=True)

    assert slug == "mono_osx.universal.zip"
    assert platform_id == "macos.universal"
