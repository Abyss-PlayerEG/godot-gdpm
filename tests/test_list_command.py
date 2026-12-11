"""
gdpm list 命令测试.

覆盖空项目提示、表格渲染 (锁版本/本地/未锁定/未知来源与排序) 与 JSON 输出.
项目文件全部落在 tmp_path, 项目根查找经 require_project 打桩.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from click.testing import CliRunner

from gdpm.cli.commands.list import list_cmd
from gdpm.config.project import ProjectConfig, write_project_config
from gdpm.lockfile.lock import write_lockfile
from gdpm.models.lock import LockEntry

if TYPE_CHECKING:
    from pathlib import Path


def _project(tmp_path: Path, *, lock_entries: list[LockEntry] | None = None) -> None:
    """写入 gdproject.toml、锁文件与 addons/ 标记."""
    write_project_config(ProjectConfig(name="proj"), tmp_path / "gdproject.toml")
    if lock_entries is not None:
        write_lockfile(lock_entries, tmp_path / "gdpm.lock")


def _addon(tmp_path: Path, dirname: str, source: str) -> None:
    """在 addons/ 下创建带 tag.gdpm 的插件目录."""
    plugin_dir = tmp_path / "addons" / dirname
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "tag.gdpm").write_text(source, encoding="utf-8")


def _invoke(monkeypatch, tmp_path: Path, args: tuple[str, ...] = ()) -> object:
    """打桩项目根后执行 list, 返回 CliRunner 结果."""
    monkeypatch.setattr("gdpm.cli.commands.list.require_project", lambda: tmp_path)
    return CliRunner().invoke(list_cmd, list(args))


def test_list_empty(monkeypatch, tmp_path) -> None:
    """无插件时提示并给出安装指引."""
    _project(tmp_path)
    result = _invoke(monkeypatch, tmp_path)

    assert result.exit_code == 0, result.output
    assert "No plugins installed." in result.output
    assert "gdpm add <plugin>" in result.output


def test_list_table(monkeypatch, tmp_path) -> None:
    """表格渲染锁版本、本地、未锁定与未知来源并按来源排序."""
    _project(
        tmp_path,
        lock_entries=[
            LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha")
        ],
    )
    _addon(tmp_path, "alpha", "store+pub/alpha")
    _addon(tmp_path, "gamma", "local+gamma")
    _addon(tmp_path, "delta", "store+pub/delta")
    _addon(tmp_path, "odd", "custom-source")

    result = _invoke(monkeypatch, tmp_path)

    assert result.exit_code == 0, result.output
    assert "Installed Plugins (4)" in result.output
    assert "v1.0.0" in result.output
    assert "local" in result.output
    assert "?" in result.output
    assert "store+pub/alpha" in result.output
    assert "local+gamma" in result.output
    assert "custom-source" in result.output
    # 按来源排序: custom < local+ < store+
    assert (
        result.output.index("custom-source")
        < result.output.index("local+gamma")
        < result.output.index("store+pub/alpha")
    )


def test_list_json(monkeypatch, tmp_path) -> None:
    """--json 输出结构化插件列表."""
    _project(
        tmp_path,
        lock_entries=[
            LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha")
        ],
    )
    _addon(tmp_path, "alpha", "store+pub/alpha")

    result = _invoke(monkeypatch, tmp_path, ("--json",))

    assert result.exit_code == 0, result.output
    rows = json.loads(result.output)
    assert rows == [
        {
            "name": "alpha",
            "slug": "alpha",
            "version": "v1.0.0",
            "source": "store+pub/alpha",
        }
    ]


def test_list_local_plugin_version(monkeypatch, tmp_path) -> None:
    """本地插件无锁条目时版本列显示 local 而非 ?."""
    _project(tmp_path, lock_entries=[])
    _addon(tmp_path, "gamma", "local+gamma")

    result = _invoke(monkeypatch, tmp_path)

    assert "gamma" in result.output
    assert "local+gamma" in result.output
    assert "?" not in result.output


def test_list_local_version_overrides_lock(monkeypatch, tmp_path) -> None:
    """本地标记优先于冲突的锁版本 (JSON 精确钉版本字段)."""
    _project(
        tmp_path,
        lock_entries=[
            LockEntry(name="gamma", version="v9.9.9", source="store+pub/gamma")
        ],
    )
    _addon(tmp_path, "gamma", "local+gamma")

    result = _invoke(monkeypatch, tmp_path, ("--json",))

    assert result.exit_code == 0, result.output
    rows = json.loads(result.output)
    assert rows[0]["version"] == "local"
    assert "v9.9.9" not in result.output
