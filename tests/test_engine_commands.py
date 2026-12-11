"""
gdpm godot 引擎管理命令测试.

覆盖 add (注册/路径与二进制校验/重复/提示取名/覆盖确认)、
remove (按名与按 ID/连带清默认/默认不相干)、use (建/并/坏配置/未解析)、
default (显示/设置/清除/格式与版本校验/托管引擎); local_engines 走真实
读写 (配置路径打桩到 tmp_path), 默认引擎经内存桩隔离 $HOME.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from click.testing import CliRunner

from gdpm.cli.commands.godot.engine import (
    godot_add,
    godot_default,
    godot_remove,
    godot_use,
)

if TYPE_CHECKING:
    from pathlib import Path


def _patch_engines_config(monkeypatch, tmp_path: Path) -> Path:
    """打桩本地引擎配置路径, 返回配置文件路径."""
    config_path = tmp_path / "local-engines.json"
    monkeypatch.setattr(
        "gdpm.config.local_engines.get_config_path", lambda: config_path
    )
    return config_path


def _write_engines(config_path: Path, engines: dict) -> None:
    """写入本地引擎配置 JSON."""
    config_path.write_text(json.dumps({"engines": engines}), encoding="utf-8")


def _patch_default_engine(monkeypatch, value: str = "") -> dict[str, str]:
    """以内存桩替代默认引擎读写, 返回可变状态."""
    state = {"value": value}
    monkeypatch.setattr(
        "gdpm.config.global_config.get_default_engine", lambda: state["value"]
    )
    monkeypatch.setattr(
        "gdpm.config.global_config.set_default_engine",
        lambda v: state.__setitem__("value", v),
    )
    monkeypatch.setattr(
        "gdpm.config.global_config.unset_default_engine",
        lambda: state.__setitem__("value", ""),
    )
    return state


def _patch_binary(
    monkeypatch, tmp_path: Path, *, version: str | None = "4.7-stable"
) -> Path:
    """打桩二进制检测与版本探测, 返回可执行文件路径."""
    binary = tmp_path / "godotbin"
    binary.write_bytes(b"")
    monkeypatch.setattr("gdpm.utils.godot.detect_godot_binary", lambda path: path)
    if version is None:
        monkeypatch.setattr("gdpm.utils.godot.get_godot_version", lambda _b: "")
    else:
        monkeypatch.setattr("gdpm.utils.godot.get_godot_version", lambda _b: version)
    return binary


# ---------- godot add ----------


def test_add_registers_engine(monkeypatch, tmp_path) -> None:
    """注册引擎并写入配置 (路径/版本齐全)."""
    config_path = _patch_engines_config(monkeypatch, tmp_path)
    target = tmp_path / "Godot"
    target.write_bytes(b"")
    _patch_binary(monkeypatch, tmp_path)

    result = CliRunner().invoke(godot_add, [str(target), "--name", "custom"])

    assert result.exit_code == 0, result.output
    assert "Added Godot custom" in result.output
    engines = json.loads(config_path.read_text(encoding="utf-8"))["engines"]
    assert engines["custom"] == {
        "path": str(target),
        "version": "4.7-stable",
    }


def test_add_path_not_exists(monkeypatch, tmp_path) -> None:
    """路径不存在时提示错误且不注册引擎."""
    config_path = _patch_engines_config(monkeypatch, tmp_path)
    result = CliRunner().invoke(godot_add, [str(tmp_path / "missing"), "--name", "x"])

    assert result.exit_code == 0, result.output
    assert "does not exist" in result.output
    # 未注册: 失败路径不创建引擎配置文件
    assert not config_path.exists()


def test_add_invalid_binary(monkeypatch, tmp_path) -> None:
    """检测不到二进制时给出完整三平台提示且不注册引擎."""
    config_path = _patch_engines_config(monkeypatch, tmp_path)
    target = tmp_path / "Godot.app"
    target.mkdir()
    monkeypatch.setattr("gdpm.utils.godot.detect_godot_binary", lambda p: None)

    result = CliRunner().invoke(godot_add, [str(target), "--name", "x"])

    assert result.exit_code == 0, result.output
    assert "Not a valid Godot application" in result.output
    assert "macOS: provide path to .app bundle" in result.output
    assert "Windows: provide path to .exe" in result.output
    assert "Linux: provide path to executable" in result.output
    # 未注册: 失败路径不创建引擎配置文件
    assert not config_path.exists()


def test_add_duplicate_path(monkeypatch, tmp_path) -> None:
    """同路径已注册时提示并跳过."""
    config_path = _patch_engines_config(monkeypatch, tmp_path)
    target = tmp_path / "Godot"
    target.write_bytes(b"")
    _write_engines(config_path, {"old": {"path": str(target)}})
    _patch_binary(monkeypatch, tmp_path)

    result = CliRunner().invoke(godot_add, [str(target), "--name", "new"])

    assert "already added as 'old'" in result.output
    engines = json.loads(config_path.read_text(encoding="utf-8"))["engines"]
    assert "new" not in engines


def test_add_prompts_for_alias_with_version_default(monkeypatch, tmp_path) -> None:
    """未指定 --name 时交互取名, 默认取版本号."""
    config_path = _patch_engines_config(monkeypatch, tmp_path)
    target = tmp_path / "Godot"
    target.write_bytes(b"")
    _patch_binary(monkeypatch, tmp_path, version="4.7-stable")

    result = CliRunner().invoke(godot_add, [str(target)], input="\n")

    assert result.exit_code == 0, result.output
    assert "Alias" in result.output
    assert "Added Godot 4.7-stable" in result.output
    engines = json.loads(config_path.read_text(encoding="utf-8"))["engines"]
    assert "4.7-stable" in engines


def test_add_no_version_uses_stem(monkeypatch, tmp_path) -> None:
    """版本探测失败时告警且回退到文件名作为别名."""
    config_path = _patch_engines_config(monkeypatch, tmp_path)
    target = tmp_path / "godotbin"
    target.write_bytes(b"")
    _patch_binary(monkeypatch, tmp_path, version=None)

    result = CliRunner().invoke(godot_add, [str(target)], input="\n")

    assert "Could not detect version" in result.output
    assert "Added Godot godotbin" in result.output
    engines = json.loads(config_path.read_text(encoding="utf-8"))["engines"]
    assert engines["godotbin"]["version"] == ""


def test_add_overwrite_accepted(monkeypatch, tmp_path) -> None:
    """同名引擎确认覆盖后写入."""
    config_path = _patch_engines_config(monkeypatch, tmp_path)
    target = tmp_path / "Godot"
    target.write_bytes(b"")
    _write_engines(config_path, {"x": {"path": "/other", "version": "4.6-stable"}})
    _patch_binary(monkeypatch, tmp_path)

    result = CliRunner().invoke(godot_add, [str(target), "--name", "x"], input="y\n")

    assert result.exit_code == 0, result.output
    assert "Added Godot x" in result.output
    engines = json.loads(config_path.read_text(encoding="utf-8"))["engines"]
    assert engines["x"]["version"] == "4.7-stable"


# ---------- godot remove ----------


def test_remove_by_id_clears_default(monkeypatch, tmp_path) -> None:
    """按 ID 移除并连带清除匹配的默认引擎."""
    config_path = _patch_engines_config(monkeypatch, tmp_path)
    _write_engines(config_path, {"steam": {"path": "/opt/g", "version": "4.7-stable"}})
    state = _patch_default_engine(monkeypatch, "steam@4.7-stable")

    result = CliRunner().invoke(godot_remove, ["steam@4.7-stable"])

    assert result.exit_code == 0, result.output
    assert "Removed engine steam" in result.output
    engines = json.loads(config_path.read_text(encoding="utf-8"))["engines"]
    assert engines == {}
    assert state["value"] == ""


def test_remove_not_found(monkeypatch, tmp_path) -> None:
    """引擎不存在时提示错误."""
    _patch_engines_config(monkeypatch, tmp_path)
    _patch_default_engine(monkeypatch)

    result = CliRunner().invoke(godot_remove, ["ghost"])

    assert "Local engine ghost not found" in result.output
    assert "gdpm godot list -id" in result.output


def test_remove_keeps_unrelated_default(monkeypatch, tmp_path) -> None:
    """默认引擎不相干时保持不变."""
    config_path = _patch_engines_config(monkeypatch, tmp_path)
    _write_engines(config_path, {"steam": {"path": "/opt/g"}})
    state = _patch_default_engine(monkeypatch, "other@1.0-stable")

    result = CliRunner().invoke(godot_remove, ["steam"])

    assert "Removed engine steam" in result.output
    assert state["value"] == "other@1.0-stable"


# ---------- godot use ----------


def _patch_use(monkeypatch, tmp_path: Path, resolved) -> None:
    """打桩引擎解析与项目根."""
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.engine.resolve_engine_id",
        lambda engine_id, example="": resolved,
    )
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.engine.find_project_root", lambda: tmp_path
    )


def test_use_creates_project_conf(monkeypatch, tmp_path) -> None:
    """首次 use 创建 .engines-conf.json."""
    _patch_use(monkeypatch, tmp_path, ("steam", "4.7-stable", "/opt/godot"))

    result = CliRunner().invoke(godot_use, ["steam@4.7-stable"])

    assert result.exit_code == 0, result.output
    assert "Set Godot engine to steam@4.7-stable" in result.output
    conf = json.loads((tmp_path / ".engines-conf.json").read_text(encoding="utf-8"))
    assert conf["godot"] == {
        "name": "steam",
        "version": "4.7-stable",
        "path": "/opt/godot",
    }


def test_use_merges_existing_conf(monkeypatch, tmp_path) -> None:
    """use 保留配置文件中的既有键."""
    (tmp_path / ".engines-conf.json").write_text(
        json.dumps({"theme": "dark"}), encoding="utf-8"
    )
    _patch_use(monkeypatch, tmp_path, ("steam", "4.7-stable", "/opt/godot"))

    CliRunner().invoke(godot_use, ["steam@4.7-stable"])

    conf = json.loads((tmp_path / ".engines-conf.json").read_text(encoding="utf-8"))
    assert conf["theme"] == "dark"
    assert conf["godot"]["name"] == "steam"


def test_use_invalid_conf_resets(monkeypatch, tmp_path) -> None:
    """配置损坏时不崩溃, 重建 godot 键."""
    (tmp_path / ".engines-conf.json").write_text("{ broken", encoding="utf-8")
    _patch_use(monkeypatch, tmp_path, ("steam", "4.7-stable", "/opt/godot"))

    result = CliRunner().invoke(godot_use, ["steam@4.7-stable"])

    assert result.exit_code == 0, result.output
    conf = json.loads((tmp_path / ".engines-conf.json").read_text(encoding="utf-8"))
    assert conf["godot"]["name"] == "steam"


def test_use_unresolved_id(monkeypatch, tmp_path) -> None:
    """引擎解析失败时不写配置."""
    _patch_use(monkeypatch, tmp_path, None)

    result = CliRunner().invoke(godot_use, ["ghost@1.0"])

    assert result.exit_code == 0, result.output
    assert not (tmp_path / ".engines-conf.json").exists()


# ---------- godot default ----------


def test_default_unset(monkeypatch, tmp_path) -> None:
    """--unset 清除默认引擎."""
    _patch_engines_config(monkeypatch, tmp_path)
    state = _patch_default_engine(monkeypatch, "steam@4.7-stable")

    result = CliRunner().invoke(godot_default, ["--unset"])

    assert result.exit_code == 0, result.output
    assert "Default engine removed" in result.output
    assert state["value"] == ""


def test_default_show_existing(monkeypatch, tmp_path) -> None:
    """无参数时显示当前默认引擎."""
    _patch_engines_config(monkeypatch, tmp_path)
    _patch_default_engine(monkeypatch, "steam@4.7-stable")

    result = CliRunner().invoke(godot_default, [])

    assert "Default engine: steam@4.7-stable" in result.output


def test_default_show_empty(monkeypatch, tmp_path) -> None:
    """无默认引擎时给出设置指引."""
    _patch_engines_config(monkeypatch, tmp_path)
    _patch_default_engine(monkeypatch, "")

    result = CliRunner().invoke(godot_default, [])

    assert "No default engine configured." in result.output
    assert "gdpm godot default <id>" in result.output


def test_default_invalid_format(monkeypatch, tmp_path) -> None:
    """ID 格式非法时提示错误."""
    _patch_engines_config(monkeypatch, tmp_path)
    _patch_default_engine(monkeypatch)
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.engine.parse_engine_id", lambda s: None
    )

    result = CliRunner().invoke(godot_default, ["no-at-sign"])

    assert "Invalid format" in result.output


def test_default_version_mismatch(monkeypatch, tmp_path) -> None:
    """本地引擎版本不符时拒绝设置."""
    config_path = _patch_engines_config(monkeypatch, tmp_path)
    _write_engines(config_path, {"steam": {"path": "/opt/g", "version": "4.6-stable"}})
    state = _patch_default_engine(monkeypatch)
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.engine.parse_engine_id",
        lambda s: ("steam", "4.7-stable"),
    )

    result = CliRunner().invoke(godot_default, ["steam@4.7-stable"])

    assert "Version mismatch" in result.output
    assert state["value"] == ""


def test_default_sets_local_engine(monkeypatch, tmp_path) -> None:
    """本地引擎版本相符时写入默认."""
    config_path = _patch_engines_config(monkeypatch, tmp_path)
    _write_engines(config_path, {"steam": {"path": "/opt/g", "version": "4.7-stable"}})
    state = _patch_default_engine(monkeypatch)
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.engine.parse_engine_id",
        lambda s: ("steam", "4.7-stable"),
    )

    result = CliRunner().invoke(godot_default, ["steam@4.7-stable"])

    assert result.exit_code == 0, result.output
    assert "Default engine set to steam@4.7-stable" in result.output
    assert state["value"] == "steam@4.7-stable"


def test_default_unknown_engine(monkeypatch, tmp_path) -> None:
    """未知引擎 (非托管) 时拒绝设置."""
    _patch_engines_config(monkeypatch, tmp_path)
    state = _patch_default_engine(monkeypatch)
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.engine.parse_engine_id",
        lambda s: ("ghost", "1.0"),
    )

    result = CliRunner().invoke(godot_default, ["ghost@1.0"])

    assert "Engine ghost not found" in result.output
    assert state["value"] == ""


def test_default_managed_gdpm_godot(monkeypatch, tmp_path) -> None:
    """托管引擎 gdpm-godot 无需本地注册即可设置."""
    _patch_engines_config(monkeypatch, tmp_path)
    state = _patch_default_engine(monkeypatch)
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.engine.parse_engine_id",
        lambda s: ("gdpm-godot", "4.7-stable"),
    )

    result = CliRunner().invoke(godot_default, ["gdpm-godot@4.7-stable"])

    assert result.exit_code == 0, result.output
    assert state["value"] == "gdpm-godot@4.7-stable"
