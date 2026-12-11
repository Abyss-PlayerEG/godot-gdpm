"""
gdpm utils.godot 解析测试.

覆盖 project.godot 各版本格式 (2.x/3.x/4.x)、版本约束推断、
二进制检测、--version 输出解析与稳定性标签 (stable/rc/beta/dev) 识别.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from gdpm.utils.godot import (
    GodotProject,
    _parse_version_string,
    detect_godot_binary,
    detect_godot_version,
    detect_version_constraint,
    get_godot_version,
    parse_project_godot,
)

if TYPE_CHECKING:
    from pathlib import Path

GODOT4_CONTENT = """
; Engine configuration file.
config_version=5

[application]
config/name="My Game"

[rendering]
renderer/rendering_method="forward_plus"
config/features=PackedStringArray("4.7", "Forward Plus")
"""

GODOT3_CONTENT = """
; Engine configuration file.
config_version=4

[application]
config/name="Old Game"

[editor]
GLES3=1

[rendering]
quality/driver/driver_name="GLES3"
config/version="3.5.2"
"""


def _write_project(tmp_path: Path, content: str) -> Path:
    """在临时目录写入 project.godot 并返回文件路径."""
    project_file = tmp_path / "project.godot"
    project_file.write_text(content, encoding="utf-8")
    return project_file


def test_parse_godot4_project(tmp_path: Path) -> None:
    """Godot 4.x: 从 config/features 提取版本与渲染器."""
    project = parse_project_godot(_write_project(tmp_path, GODOT4_CONTENT))

    assert project.name == "My Game"
    assert project.config_version == 5
    assert project.godot_version == "4.7"
    assert project.renderer == "Forward Plus"
    assert project.features == ["4.7", "Forward Plus"]


@pytest.mark.parametrize(
    ("feature", "renderer"),
    [
        ("Forward Plus", "Forward Plus"),
        ("Mobile", "Mobile"),
        ("GL Compatibility", "GL Compatibility"),
        ("GLES2", "GLES2"),
        ("GLES3", "GLES3"),
    ],
)
def test_parse_godot4_renderer(tmp_path: Path, feature: str, renderer: str) -> None:
    """Godot 4.x: features 中的渲染器名映射为 renderer."""
    content = (
        f'config_version=5\nconfig/features=PackedStringArray("4.6", "{feature}")\n'
    )
    project = parse_project_godot(_write_project(tmp_path, content))

    assert project.renderer == renderer


def test_parse_godot3_project(tmp_path: Path) -> None:
    """Godot 3.x: 从 config/version 提取版本, 内容含 GLES3."""
    project = parse_project_godot(_write_project(tmp_path, GODOT3_CONTENT))

    assert project.name == "Old Game"
    assert project.config_version == 4
    assert project.godot_version == "3.5.2"
    assert project.renderer == "GLES3"


def test_parse_godot3_gles2(tmp_path: Path) -> None:
    """Godot 3.x: 内容含 GLES2 时渲染器为 GLES2."""
    content = GODOT3_CONTENT.replace("GLES3", "GLES2")
    project = parse_project_godot(_write_project(tmp_path, content))

    assert project.renderer == "GLES2"


def test_parse_legacy_name_fallback(tmp_path: Path) -> None:
    """无 config_version 时回退到顶层 name= 解析."""
    project = parse_project_godot(
        _write_project(tmp_path, 'name="Ancient"\nversion="1.0"\n')
    )

    assert project.name == "Ancient"
    assert project.config_version == 0
    assert project.godot_version == ""


def test_parse_too_old_keeps_recognition_fields(tmp_path: Path) -> None:
    """过旧格式保留名称与 config_version, 由调用方拒绝."""
    project = parse_project_godot(
        _write_project(tmp_path, 'config_version=3\nname="Ancient"\n')
    )

    assert project.name == "Ancient"
    assert project.config_version == 3
    assert project.godot_version == ""
    assert project.version_constraint == ">=3.0"


def test_parse_missing_file_returns_empty(tmp_path: Path) -> None:
    """文件不存在时返回空对象."""
    project = parse_project_godot(tmp_path / "project.godot")

    assert project == GodotProject()


@pytest.mark.parametrize(
    ("godot_version", "expected"),
    [
        ("4.7", ">=4.7.0"),
        ("4.7.2", ">=4.7.0"),
        ("", ">=3.0"),
        ("4", ">=4"),
    ],
)
def test_version_constraint(godot_version: str, expected: str) -> None:
    """版本约束: 主次版本拼 .0, 缺失回退 >=3.0, 单段原样."""
    project = GodotProject(godot_version=godot_version)

    assert project.version_constraint == expected


def test_detect_version_wrappers(tmp_path: Path) -> None:
    """detect_* 包装: 有项目时返回检出的版本与约束 (无项目见下一用例)."""
    _write_project(tmp_path, GODOT4_CONTENT)

    assert detect_godot_version(tmp_path) == "4.7"
    assert detect_version_constraint(tmp_path) == ">=4.7.0"


def test_detect_version_wrappers_without_project(tmp_path: Path) -> None:
    """无 project.godot 时 detect_* 返回空版本与 >=3.0."""
    assert detect_godot_version(tmp_path) == ""
    assert detect_version_constraint(tmp_path) == ">=3.0"


def test_detect_binary_missing(tmp_path: Path) -> None:
    """路径不存在返回 None."""
    assert detect_godot_binary(tmp_path / "nope") is None


def test_detect_binary_plain_file(tmp_path: Path) -> None:
    """普通文件直接返回自身."""
    binary = tmp_path / "godot"
    binary.write_bytes(b"")

    assert detect_godot_binary(binary) == binary


def test_detect_binary_directory(tmp_path: Path) -> None:
    """非 .app 目录返回 None."""
    assert detect_godot_binary(tmp_path) is None


def test_detect_binary_app_bundle(tmp_path: Path) -> None:
    """.app 捆绑包返回 Contents/MacOS/Godot."""
    app = tmp_path / "Godot.app"
    binary = app / "Contents" / "MacOS" / "Godot"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"")

    assert detect_godot_binary(app) == binary


def test_detect_binary_app_same_stem(tmp_path: Path) -> None:
    """.app 无 Godot 时回退同名二进制 (Godot_mono.app)."""
    app = tmp_path / "Godot_mono.app"
    binary = app / "Contents" / "MacOS" / "Godot_mono"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"")

    assert detect_godot_binary(app) == binary


def test_detect_binary_app_without_binary(tmp_path: Path) -> None:
    """.app 内无二进制返回 None."""
    app = tmp_path / "Godot.app"
    (app / "Contents").mkdir(parents=True)

    assert detect_godot_binary(app) is None


def test_get_godot_version_success(monkeypatch, tmp_path: Path) -> None:
    """运行 --version 成功时解析输出."""
    binary = tmp_path / "godot"
    binary.write_bytes(b"")

    def _run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        del args, kwargs
        return subprocess.CompletedProcess(
            args=["godot"], returncode=0, stdout="4.7.0.stable.official.h\n", stderr=""
        )

    monkeypatch.setattr("gdpm.utils.godot.subprocess.run", _run)

    assert get_godot_version(binary) == "4.7-stable"


def test_get_godot_version_nonzero_exit(monkeypatch, tmp_path: Path) -> None:
    """返回码非 0 时丢弃输出返回空串 (桩带真实输出使守卫可判别)."""
    binary = tmp_path / "godot"
    binary.write_bytes(b"")

    def _run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        del args, kwargs
        return subprocess.CompletedProcess(
            args=["godot"],
            returncode=1,
            stdout="4.7.0.stable.official.h\n",
            stderr="boom",
        )

    monkeypatch.setattr("gdpm.utils.godot.subprocess.run", _run)

    assert get_godot_version(binary) == ""


def test_get_godot_version_exception(monkeypatch, tmp_path: Path) -> None:
    """二进制无法执行时返回空串."""
    binary = tmp_path / "godot"
    binary.write_bytes(b"")

    def _run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        del args, kwargs
        raise FileNotFoundError("no such binary")

    monkeypatch.setattr("gdpm.utils.godot.subprocess.run", _run)

    assert get_godot_version(binary) == ""


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("4.7.0.stable.official.h", "4.7-stable"),
        ("3.6.2.stable.official.h", "3.6.2-stable"),
        ("4.7.0.rc1.official.h", "4.7-rc1"),
        ("4.7.0.beta2.official.h", "4.7-beta2"),
        ("4.7.0.dev3.official.h", "4.7-dev3"),
        ("4.7", "4.7"),
        ("4.7.2.custom.build", "4.7"),
    ],
)
def test_parse_version_string(raw: str, expected: str) -> None:
    """版本串解析: 稳定性标签含数字后缀, 0 补丁省略, 非零保留."""
    assert _parse_version_string(raw) == expected
