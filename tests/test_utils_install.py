"""
gdpm utils.install 平台分支测试.

get_install_type / get_platform / get_godot_platform / get_godot_ext
的全平台分支经 monkeypatch 覆盖 (本机只跑 Linux, Windows/macOS 路径靠打桩).
"""

from __future__ import annotations

import sys
from importlib.metadata import PackageNotFoundError

import pytest

from gdpm.utils.install import (
    get_godot_ext,
    get_godot_platform,
    get_install_type,
    get_platform,
)


def test_install_type_binary(monkeypatch) -> None:
    """PyInstaller 冻结环境判定为 binary."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    assert get_install_type() == "binary"


def test_install_type_pip(monkeypatch) -> None:
    """importlib 能解析到发行版时判定为 pip."""
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.2.3")

    assert get_install_type() == "pip"


def test_install_type_source(monkeypatch) -> None:
    """发行版不可解析时回退为 source (源码运行)."""
    monkeypatch.setattr(
        "importlib.metadata.version",
        lambda name: (_ for _ in ()).throw(PackageNotFoundError(name)),
    )

    assert get_install_type() == "source"


@pytest.mark.parametrize(
    ("system", "machine", "arch", "expected"),
    [
        ("Darwin", "arm64", ("64bit", ""), "macOS arm64"),
        ("Windows", "AMD64", ("64bit", ""), "Windows x64"),
        ("Windows", "AMD64", ("32bit", ""), "Windows x86"),
        ("Linux", "aarch64", ("64bit", ""), "Linux aarch64"),
    ],
)
def test_platform_profile(
    monkeypatch, system: str, machine: str, arch: tuple[str, str], expected: str
) -> None:
    """系统/架构组合 → 展示用平台描述."""
    monkeypatch.setattr("platform.system", lambda: system)
    monkeypatch.setattr("platform.machine", lambda: machine)
    monkeypatch.setattr("platform.architecture", lambda: arch)

    assert get_platform() == expected


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [
        ("Darwin", "arm64", "macos.universal"),
        ("Windows", "AMD64", "win64"),
        ("Linux", "x86_64", "linux.x86_64"),
        ("Linux", "amd64", "linux.x86_64"),
        ("Linux", "aarch64", "linux.arm64"),
        ("Linux", "arm64", "linux.arm64"),
        ("Linux", "riscv64", "linux.x86_64"),
    ],
)
def test_godot_platform_mapping(
    monkeypatch, system: str, machine: str, expected: str
) -> None:
    """Godot 下载资产的平台标识映射 (含未知架构回退)."""
    monkeypatch.setattr("platform.system", lambda: system)
    monkeypatch.setattr("platform.machine", lambda: machine)

    assert get_godot_platform() == expected


@pytest.mark.parametrize(
    ("system", "expected"),
    [("Windows", "exe.zip"), ("Linux", "zip"), ("Darwin", "zip")],
)
def test_godot_ext_by_system(monkeypatch, system: str, expected: str) -> None:
    """下载包后缀: Windows 为 exe.zip, 其余为 zip."""
    monkeypatch.setattr("platform.system", lambda: system)

    assert get_godot_ext() == expected
