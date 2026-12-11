"""
godot common 平台分支缺口行测试 (收官包).

覆盖 ensure_executable 的 Windows 早返回与权限 OSError 静默兜底、
find_engine_binary 的目录扫描 OSError 兜底与 Windows .exe / macOS 无后缀
回退、prepare_engine_dir 的 Darwin xattr 分支, 以及 find_engine /
resolve_engine_path 的本地引擎命中与落空路径.

约定: 全部用 tmp_path + monkeypatch; 涉及 Path.home()/mkdir 的用例先把
Path.home 钉到 tmp_path 再调用; 绝不触碰真实 $HOME / 网络 / 真实时间.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from gdpm.cli.commands.godot.common import (
    _find_managed_binary,
    ensure_executable,
    find_engine,
    find_engine_binary,
    prepare_engine_dir,
    resolve_engine_path,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


def _touch(path: Path) -> Path:
    """创建空文件 (含父目录)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def _stub_iterdir(
    monkeypatch,
    *,
    root: Path,
    unreadable: Path,
    root_listing: tuple[Path, ...] | None = None,
) -> None:
    """打桩 Path.iterdir: unreadable 目录抛 OSError.

    root_listing 给定时, 根目录 iterdir 被钉成固定子目录列表 —— 扫描顺序
    不再依赖文件系统, 保证"先扫坏目录、再扫含二进制的目录"这一顺序确定.
    """
    real_iterdir = Path.iterdir

    def _fake(self: Path) -> Iterator[Path]:
        if root_listing is not None and self == root:
            return iter(root_listing)
        if self == unreadable:
            raise OSError("目录不可读")
        return real_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", _fake)


def _write_local_engines(
    tmp_path: Path, monkeypatch, engines: dict[str, dict[str, str]]
) -> None:
    """把 Path.home 钉到 tmp_path 并写入 local-engines.json."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    conf = tmp_path / ".gdpm" / "local-engines.json"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text(json.dumps({"engines": engines}), encoding="utf-8")


def test_ensure_executable_windows_skips_chmod(tmp_path, monkeypatch) -> None:
    """Windows: 无执行位概念, 早返回且绝不调用 chmod."""
    target = _touch(tmp_path / "Godot")
    monkeypatch.setattr(platform, "system", lambda: "Windows")

    def _no_chmod(*args, **kwargs) -> None:
        raise AssertionError("Windows 上不应调用 chmod")

    monkeypatch.setattr(Path, "chmod", _no_chmod)

    assert ensure_executable(target) is None


def test_ensure_executable_chmod_oserror_is_swallowed(tmp_path, monkeypatch) -> None:
    """chmod 抛 OSError: 静默吞掉, 不向调用方传播."""
    target = _touch(tmp_path / "Godot")
    target.chmod(0o644)
    monkeypatch.setattr(platform, "system", lambda: "Linux")

    def _deny(path: Path, mode: int) -> None:
        del path, mode
        raise OSError("chmod 被拒绝")

    monkeypatch.setattr(Path, "chmod", _deny)

    assert ensure_executable(target) is None


def test_ensure_executable_access_oserror_is_swallowed(tmp_path, monkeypatch) -> None:
    """os.access 抛 OSError: 同样静默吞掉, 不向调用方传播."""
    target = _touch(tmp_path / "Godot")
    monkeypatch.setattr(platform, "system", lambda: "Linux")

    def _deny(*args, **kwargs) -> bool:
        raise OSError("access 失败")

    monkeypatch.setattr(os, "access", _deny)

    assert ensure_executable(target) is None


def test_find_engine_binary_unreadable_root_returns_none(tmp_path, monkeypatch) -> None:
    """根目录 iterdir 抛 OSError: 建搜索列表失败直接返回 None."""
    _touch(tmp_path / "Godot_v4.7-stable_linux.x86_64")

    def _boom(self: Path) -> Iterator[Path]:
        raise OSError("根目录不可读")

    monkeypatch.setattr(Path, "iterdir", _boom)

    assert find_engine_binary(tmp_path) is None


def test_windows_scan_skips_unreadable_subdir(tmp_path, monkeypatch) -> None:
    """Windows: 不可读子目录被跳过后仍找到可用 exe."""
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    bad = tmp_path / "locked"
    bad.mkdir()
    good = tmp_path / "release"
    exe = _touch(good / "Godot_v4.7-stable_win64.exe")
    # 固定列表保证 bad 先于 good 被扫描, except 兜底必须是"跳过继续"
    _stub_iterdir(monkeypatch, root=tmp_path, unreadable=bad, root_listing=(bad, good))

    assert find_engine_binary(tmp_path) == str(exe)


def test_windows_only_console_exe_returns_first(tmp_path, monkeypatch) -> None:
    """仅剩 console 版 exe: 回退返回第一个 exe 而非 None."""
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    exe = _touch(tmp_path / "Godot_v4.7-stable_win64_console.exe")

    assert find_engine_binary(tmp_path) == str(exe)


def test_windows_without_exe_returns_none(tmp_path, monkeypatch) -> None:
    """无 .exe: 返回 None, 不落入 Linux 循环误命中同名文件."""
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    # 哨兵: 无后缀 Godot 文件, 若 return None 被删会从 Linux 循环漏出
    _touch(tmp_path / "Godot")

    assert find_engine_binary(tmp_path) is None


def test_linux_skips_unreadable_dir_finds_binary(tmp_path, monkeypatch) -> None:
    """Linux: 不可读子目录被跳过后仍命中后续目录里的二进制."""
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    bad = tmp_path / "locked"
    bad.mkdir()
    good = tmp_path / "release"
    binary = _touch(good / "Godot_v4.7-stable_linux.x86_64")
    _stub_iterdir(monkeypatch, root=tmp_path, unreadable=bad, root_listing=(bad, good))

    assert find_engine_binary(tmp_path) == str(binary)


def test_macos_fallback_skips_unreadable_dir_then_finds(tmp_path, monkeypatch) -> None:
    """macOS 无后缀回退: 跳过不可读目录后仍找到无后缀二进制并恢复执行位."""
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    bad = tmp_path / "locked"
    bad.mkdir()
    good = tmp_path / "release"
    # 小写且无后缀: 只有回退循环能命中, Linux 循环 (Godot 前缀) 不会抢先
    binary = _touch(good / "godot")
    binary.chmod(0o644)
    _stub_iterdir(monkeypatch, root=tmp_path, unreadable=bad, root_listing=(bad, good))

    result = find_engine_binary(tmp_path)

    assert result == str(binary)
    assert os.access(binary, os.X_OK)


def test_macos_scan_exhausted_returns_none(tmp_path, monkeypatch) -> None:
    """macOS 两轮扫描穷尽: 有后缀文件不匹配、坏目录被跳过, 最终 None."""
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    _touch(tmp_path / "godot.zip")
    bad = tmp_path / "locked"
    bad.mkdir()
    _stub_iterdir(monkeypatch, root=tmp_path, unreadable=bad)

    assert find_engine_binary(tmp_path) is None


def test_prepare_engine_dir_darwin_xattr_and_exec_bit(tmp_path, monkeypatch) -> None:
    """Darwin: 对 .app 调 xattr -cr, 并为 Contents/MacOS 二进制恢复执行位."""
    app = tmp_path / "Godot.app"
    # 小写文件名: rglob 的 Godot* 扫描不会掩盖 490 行 ensure_executable
    binary = _touch(app / "Contents" / "MacOS" / "godot")
    binary.chmod(0o644)
    assert not os.access(binary, os.X_OK)
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    calls: list[tuple[list[str], dict[str, bool]]] = []

    def _fake_run(args: list[str], **kwargs: bool) -> None:
        calls.append((list(args), dict(kwargs)))

    monkeypatch.setattr(subprocess, "run", _fake_run)

    prepare_engine_dir(tmp_path)

    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args == ["xattr", "-cr", str(app)]
    assert kwargs == {"check": False, "capture_output": True}
    assert os.access(binary, os.X_OK)


def test_find_managed_binary_empty_version_returns_none(tmp_path, monkeypatch) -> None:
    """空版本在触碰引擎目录前短路: 不返回结果也不创建 ~/.gdpm."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    assert _find_managed_binary("") is None
    assert not (tmp_path / ".gdpm").exists()


@pytest.mark.parametrize(
    "queried",
    ["4.7-stable", ""],
    ids=["explicit-version", "empty-version"],
)
def test_find_engine_local_engine_hit(tmp_path, monkeypatch, queried: str) -> None:
    """本地注册表命中: 版本相等或查询留空都直接返回注册路径."""
    _write_local_engines(
        tmp_path,
        monkeypatch,
        {"steam": {"path": "/opt/Godot", "version": "4.7-stable"}},
    )

    assert find_engine("steam", queried) == "/opt/Godot"


def test_find_engine_unknown_name_returns_none(tmp_path, monkeypatch) -> None:
    """未知名字全不中: 不命中本地注册表, 也不误命中托管引擎目录."""
    _write_local_engines(
        tmp_path,
        monkeypatch,
        {"steam": {"path": "/opt/Godot", "version": "4.7-stable"}},
    )
    _touch(tmp_path / ".gdpm" / "engines" / "4.7-stable" / "Godot")

    assert find_engine("nonexistent", "4.7-stable") is None


def test_resolve_engine_path_local_name_returns_path(tmp_path, monkeypatch) -> None:
    """本地引擎按名称解析: 忽略版本, 直接返回注册路径."""
    _write_local_engines(
        tmp_path,
        monkeypatch,
        {"steam": {"path": "/opt/Godot", "version": "4.7-stable"}},
    )

    assert resolve_engine_path("steam", "9.9-stable") == "/opt/Godot"


def test_resolve_engine_path_unknown_name_returns_empty(tmp_path, monkeypatch) -> None:
    """本地未知名字: 返回空串而非抛错."""
    _write_local_engines(
        tmp_path,
        monkeypatch,
        {"steam": {"path": "/opt/Godot", "version": "4.7-stable"}},
    )

    assert resolve_engine_path("ghost", "") == ""


def test_macos_fallback_prefers_godot_named_over_junk(tmp_path, monkeypatch) -> None:
    """杂物 (LICENSE) 字典序在前时仍选中 godot 二进制 (回归: 曾误选杂物)."""
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    good = tmp_path / "release"
    # LICENSE < godot (大写字典序靠前), 旧无筛选实现会先命中它
    _touch(good / "LICENSE")
    binary = _touch(good / "godot")
    binary.chmod(0o644)
    _stub_iterdir(
        monkeypatch,
        root=tmp_path,
        unreadable=tmp_path / "never-exists",
        root_listing=(good,),
    )

    result = find_engine_binary(tmp_path)

    assert result == str(binary)
    assert os.access(binary, os.X_OK)
    assert not os.access(good / "LICENSE", os.X_OK)


def test_macos_fallback_with_only_junk_returns_none(tmp_path, monkeypatch) -> None:
    """目录只有无后缀文档杂物: 返回 None 而非把 LICENSE 当引擎."""
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    good = tmp_path / "release"
    _touch(good / "LICENSE")
    _touch(good / "AUTHORS")
    _stub_iterdir(
        monkeypatch,
        root=tmp_path,
        unreadable=tmp_path / "never-exists",
        root_listing=(good,),
    )

    assert find_engine_binary(tmp_path) is None
