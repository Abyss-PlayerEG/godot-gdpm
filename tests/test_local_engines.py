"""
本地引擎配置 (config.local_engines) 测试.

覆盖配置路径拼装 (纯拼接无 IO)、损坏与非 dict JSON 兜底、旧格式纯
字符串兼容、按名移除未命中、按名查找两态; 配置路径打桩到 tmp_path,
绝不触碰真实 $HOME.
"""

from __future__ import annotations

import json
from pathlib import Path

from gdpm.config.local_engines import (
    LocalEngine,
    get_config_path,
    get_local_engine,
    load_config,
    load_local_engines,
    remove_local_engine,
)


def _patch_config_path(tmp_path: Path, monkeypatch) -> Path:
    """打桩配置文件路径到临时目录, 返回配置文件路径."""
    config_path = tmp_path / "local-engines.json"
    monkeypatch.setattr(
        "gdpm.config.local_engines.get_config_path", lambda: config_path
    )
    return config_path


def _write_config(tmp_path: Path, monkeypatch, config: dict) -> Path:
    """打桩配置路径并写入配置 JSON, 返回配置文件路径."""
    config_path = _patch_config_path(tmp_path, monkeypatch)
    config_path.write_text(json.dumps(config), encoding="utf-8")
    return config_path


def test_get_config_path_under_home_gdpm_dir(tmp_path: Path, monkeypatch) -> None:
    """配置路径固定为 ~/.gdpm/local-engines.json, 且纯拼接不创建目录."""
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))

    assert get_config_path() == tmp_path / ".gdpm" / "local-engines.json"
    assert not (tmp_path / ".gdpm").exists()


def test_load_config_corrupt_json_returns_empty(tmp_path: Path, monkeypatch) -> None:
    """JSON 损坏时返回空字典而不是抛异常."""
    config_path = _patch_config_path(tmp_path, monkeypatch)
    config_path.write_text("{not json", encoding="utf-8")

    assert load_config() == {}


def test_load_config_non_dict_json_returns_empty(tmp_path: Path, monkeypatch) -> None:
    """JSON 合法但根不是 dict (如数组) 时返回空字典."""
    config_path = _patch_config_path(tmp_path, monkeypatch)
    config_path.write_text("[1, 2, 3]", encoding="utf-8")

    assert load_config() == {}


def test_load_local_engines_legacy_string_value(tmp_path: Path, monkeypatch) -> None:
    """旧格式兼容: engines 值是纯路径字符串时转为 LocalEngine 且 version 为空."""
    _write_config(tmp_path, monkeypatch, {"engines": {"steam": "/opt/godot"}})

    assert load_local_engines() == {"steam": LocalEngine(path="/opt/godot")}


def test_remove_missing_name_returns_false(tmp_path: Path, monkeypatch) -> None:
    """remove_local_engine 未命中返回 False, 且不重写配置文件."""
    config = {"engines": {"steam": {"path": "/x", "version": "4.7"}}}
    config_path = _write_config(tmp_path, monkeypatch, config)
    before = config_path.read_text(encoding="utf-8")

    assert remove_local_engine("ghost") is False
    assert config_path.read_text(encoding="utf-8") == before


def test_get_local_engine_existing_returns_entry(tmp_path: Path, monkeypatch) -> None:
    """按名查找命中时返回带 path/version 的条目."""
    config = {"engines": {"steam": {"path": "/x", "version": "4.7-stable"}}}
    _write_config(tmp_path, monkeypatch, config)

    assert get_local_engine("steam") == LocalEngine(path="/x", version="4.7-stable")


def test_get_local_engine_missing_returns_none(tmp_path: Path, monkeypatch) -> None:
    """按名查找未命中时返回 None."""
    _write_config(tmp_path, monkeypatch, {"engines": {}})

    assert get_local_engine("ghost") is None
