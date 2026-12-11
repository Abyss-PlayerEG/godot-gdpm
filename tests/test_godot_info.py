"""
gdpm godot info 命令测试.

覆盖项目级 .engines-conf.json 配置、默认引擎回退 (含无 @ 的 id 与
非法 JSON/非对象 JSON)、无引擎时的错误提示; 引擎解析经打桩隔离.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from click.testing import CliRunner

from gdpm.cli.commands.godot.info import godot_info

if TYPE_CHECKING:
    from pathlib import Path


def _invoke(monkeypatch, tmp_path: Path, *, default_engine: str = "") -> object:
    """打桩项目根、默认引擎与路径解析后执行 godot info."""
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.info.find_project_root", lambda: tmp_path
    )
    monkeypatch.setattr(
        "gdpm.config.global_config.get_default_engine",
        lambda: default_engine,
    )
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.info.resolve_engine_path",
        lambda name, version: f"/engines/{name}-{version}/godot",
    )
    return CliRunner().invoke(godot_info, [])


def test_godot_info_project_conf(monkeypatch, tmp_path) -> None:
    """项目级引擎配置优先显示, 不标记 (default)."""
    (tmp_path / ".engines-conf.json").write_text(
        json.dumps(
            {
                "godot": {
                    "name": "steam-godot",
                    "version": "4.7-stable",
                    "path": "/opt/godot/godot",
                }
            }
        ),
        encoding="utf-8",
    )
    result = _invoke(monkeypatch, tmp_path, default_engine="other@1.0-stable")

    assert result.exit_code == 0, result.output
    assert "steam-godot" in result.output
    assert "4.7-stable" in result.output
    assert "steam-godot@4.7-stable" in result.output
    assert "(default)" not in result.output
    assert "/opt/godot/godot" in result.output


def test_godot_info_falls_back_to_default(monkeypatch, tmp_path) -> None:
    """无项目配置时回退到默认引擎并标记 (default)."""
    result = _invoke(monkeypatch, tmp_path, default_engine="steam-godot@4.7-stable")

    assert result.exit_code == 0, result.output
    assert "steam-godot" in result.output
    assert "(default)" in result.output
    assert "/engines/steam-godot-4.7-stable/godot" in result.output


def test_godot_info_default_id_without_version(monkeypatch, tmp_path) -> None:
    """默认引擎 id 不含 @ 时不崩溃, 版本留空."""
    result = _invoke(monkeypatch, tmp_path, default_engine="solo")

    assert result.exit_code == 0, result.output
    assert "solo" in result.output
    assert "(default)" in result.output
    # 桩按 (name, version) 拼路径: version 为空才出现 "solo-"
    assert "/engines/solo-/godot" in result.output


def test_godot_info_no_engine_configured(monkeypatch, tmp_path) -> None:
    """无任何引擎配置时给出错误提示."""
    result = _invoke(monkeypatch, tmp_path, default_engine="")

    assert result.exit_code == 0, result.output
    assert "No Godot engine configured." in result.output
    assert "gdpm godot list -id" in result.output


def test_godot_info_invalid_conf_json(monkeypatch, tmp_path) -> None:
    """非法 JSON 回退到默认引擎而非崩溃."""
    (tmp_path / ".engines-conf.json").write_text("{ not valid json", encoding="utf-8")
    result = _invoke(monkeypatch, tmp_path, default_engine="steam@4.7-stable")

    assert result.exit_code == 0, result.output
    assert "(default)" in result.output


def test_godot_info_conf_not_object(monkeypatch, tmp_path) -> None:
    """JSON 非对象 (如数组) 时回退到默认引擎而非崩溃."""
    (tmp_path / ".engines-conf.json").write_text("[]", encoding="utf-8")
    result = _invoke(monkeypatch, tmp_path, default_engine="steam@4.7-stable")

    assert result.exit_code == 0, result.output
    assert "(default)" in result.output


def test_godot_info_conf_without_godot_key(monkeypatch, tmp_path) -> None:
    """配置文件缺少 godot 键时回退到默认引擎."""
    (tmp_path / ".engines-conf.json").write_text(
        json.dumps({"other": 1}), encoding="utf-8"
    )
    result = _invoke(monkeypatch, tmp_path, default_engine="steam@4.7-stable")

    assert result.exit_code == 0, result.output
    assert "(default)" in result.output
