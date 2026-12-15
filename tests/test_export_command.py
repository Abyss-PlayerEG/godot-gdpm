"""
gdpm export 命令测试.

覆盖 manifest 生成 (锁版本/约束回退/本地 zip 打包/dev 依赖/addons 扫描兜底)、
缺 zip 的本地插件跳过、自定义与默认输出路径.
"""

from __future__ import annotations

import json
import zipfile
from typing import TYPE_CHECKING

from click.testing import CliRunner

from gdpm.cli.commands.export import export
from gdpm.config.project import ProjectConfig, write_project_config
from gdpm.lockfile.lock import write_lockfile
from gdpm.models.dependency import Dependency
from gdpm.models.lock import LockEntry

if TYPE_CHECKING:
    from pathlib import Path


def _setup(tmp_path: Path) -> None:
    """构造含锁文件、本地 zip 与 addons 扫描项的项目."""
    config = ProjectConfig(
        name="proj",
        godot=">=4.0",
        dependencies={
            "alpha": Dependency.from_spec("alpha", "^1.0.0", publisher_slug="pub"),
            "beta": Dependency.from_spec("beta", "^2.0.0"),
            "gamma": Dependency.from_spec("gamma", "*", is_local=True),
            "delta": Dependency.from_spec("delta", "*", is_local=True),
        },
        dev_dependencies={
            "epsi": Dependency.from_spec("epsi", "~0.3.0", publisher_slug="pub")
        },
    )
    write_project_config(config, tmp_path / "gdproject.toml")
    write_lockfile(
        [
            LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha"),
            LockEntry(name="omega", version="v2.0.0", source="store+pub/omega"),
        ],
        tmp_path / "gdpm.lock",
    )

    local_dir = tmp_path / "gdpm-local"
    local_dir.mkdir()
    (local_dir / "gamma.zip").write_bytes(b"local-gamma")
    (local_dir / "zeta.zip").write_bytes(b"local-zeta")

    addons = tmp_path / "addons"
    for dirname, source in {
        "omega": "store+pub/omega",
        "zeta": "local+zeta",
        "nona": "local+nona",
    }.items():
        plugin_dir = addons / dirname
        plugin_dir.mkdir(parents=True)
        (plugin_dir / "tag.gdpm").write_text(source, encoding="utf-8")


def _invoke(monkeypatch, tmp_path: Path, args: tuple[str, ...] = ()) -> object:
    """打桩项目根后执行 export, 返回 CliRunner 结果."""
    monkeypatch.setattr("gdpm.cli.commands.export.require_project", lambda: tmp_path)
    return CliRunner().invoke(export, list(args))


def _read_manifest(zip_path: Path) -> dict:
    """打开归档并解析 manifest.json."""
    with zipfile.ZipFile(zip_path) as zf:
        return json.loads(zf.read("manifest.json"))


def test_export_manifest_with_custom_output(monkeypatch, tmp_path) -> None:
    """自定义输出路径: manifest 收录全部插件, 本地 zip 打入归档."""
    _setup(tmp_path)
    out = tmp_path / "backup.zip"
    result = _invoke(monkeypatch, tmp_path, ("-o", str(out)))

    assert result.exit_code == 0, result.output
    assert "6 plugin(s)" in result.output
    assert "2 local plugin(s)" in result.output
    # Rich 在 80 列处折行会把长路径截断成多行, 去掉换行后再匹配
    assert str(out) in result.output.replace("\n", "")

    manifest = _read_manifest(out)
    assert manifest["version"] == 1
    assert manifest["project"] == {"name": "proj", "godot": ">=4.0"}
    plugins = {p["name"]: p for p in manifest["plugins"]}

    # 锁文件提供版本与来源
    assert plugins["alpha"]["version"] == "v1.0.0"
    assert plugins["alpha"]["source"] == "store+pub/alpha"
    assert plugins["alpha"]["type"] == "store"
    assert plugins["alpha"]["publisher"] == "pub"
    # 无锁时回退到约束, 来源为空
    assert plugins["beta"]["version"]
    assert plugins["beta"]["source"] == ""
    assert plugins["beta"]["type"] == "store"
    # dev 依赖同样收录
    assert plugins["epsi"]["type"] == "store"
    # 本地插件记录归档内路径
    assert plugins["gamma"] == {
        "name": "gamma",
        "version": "local",
        "source": "local",
        "type": "local",
        "file": "local-plugins/gamma.zip",
    }
    # addons 扫描兜底: 配置外的 store 与本地插件
    assert plugins["omega"]["version"] == "v2.0.0"
    assert plugins["zeta"]["file"] == "local-plugins/zeta.zip"
    # 缺 zip 的本地插件不进清单
    assert "delta" not in plugins
    assert "nona" not in plugins

    with zipfile.ZipFile(out) as zf:
        names = zf.namelist()
    assert "local-plugins/gamma.zip" in names
    assert "local-plugins/zeta.zip" in names
    assert "local-plugins/nona.zip" not in names


def test_export_default_output_path(monkeypatch, tmp_path) -> None:
    """未指定 -o 时写入 output/<项目名>-<日期>.zip."""
    _setup(tmp_path)
    result = _invoke(monkeypatch, tmp_path)

    assert result.exit_code == 0, result.output
    matches = list((tmp_path / "output").glob("proj-*.zip"))
    assert len(matches) == 1
    assert "Exported to" in result.output
    assert "output" in result.output


def test_export_without_local_plugins(monkeypatch, tmp_path) -> None:
    """无本地插件时不显示 local 行."""
    config = ProjectConfig(
        name="solo",
        dependencies={
            "alpha": Dependency.from_spec("alpha", "^1.0.0", publisher_slug="pub")
        },
    )
    write_project_config(config, tmp_path / "gdproject.toml")
    out = tmp_path / "solo.zip"
    result = _invoke(monkeypatch, tmp_path, ("-o", str(out)))

    assert result.exit_code == 0, result.output
    assert "1 plugin(s)" in result.output
    assert "local plugin(s)" not in result.output
    manifest = _read_manifest(out)
    assert [p["name"] for p in manifest["plugins"]] == ["alpha"]
