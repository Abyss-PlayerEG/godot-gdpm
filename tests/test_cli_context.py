"""
gdpm cli.context 测试.

覆盖 get_project_context 的项目解析 (自定义 addons_dir、锁映射、
dev 依赖覆盖同名运行依赖) 与非项目拒绝, 以及 get_services 的服务装配.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from gdpm.cli.context import get_project_context, get_services
from gdpm.config.project import ProjectConfig, write_project_config
from gdpm.lockfile.lock import write_lockfile
from gdpm.models.dependency import Dependency
from gdpm.models.lock import LockEntry

if TYPE_CHECKING:
    from pathlib import Path


def test_get_project_context_builds(tmp_path: Path, monkeypatch) -> None:
    """解析根目录/自定义 addons_dir/锁映射, dev 依赖覆盖同名运行依赖."""
    monkeypatch.chdir(tmp_path)
    config = ProjectConfig(
        name="proj",
        addons_dir="mods",
        dependencies={"alpha": Dependency.from_spec("alpha", "^1.0.0")},
        dev_dependencies={
            "alpha": Dependency.from_spec("alpha", "^2.0.0", is_dev=True),
            "beta": Dependency.from_spec("beta", "*", is_dev=True),
        },
    )
    write_project_config(config, tmp_path / "gdproject.toml")
    write_lockfile(
        [LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha")],
        tmp_path / "gdpm.lock",
    )

    ctx = get_project_context()

    assert ctx.root == tmp_path
    assert ctx.config.name == "proj"
    assert ctx.addons_dir == tmp_path / "mods"
    assert ctx.lock_path == tmp_path / "gdpm.lock"
    assert ctx.lock_map["alpha"].version == "v1.0.0"
    assert set(ctx.all_deps) == {"alpha", "beta"}
    assert ctx.all_deps["alpha"].is_dev is True
    assert ctx.all_deps["beta"].is_dev is True


def test_get_project_context_requires_project(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """非 gdpm 项目 (无 gdproject.toml) 时报错并以 1 退出.

    与 test_cli_common 的 require_project 用例分层: 那边钉 require_project
    本身, 这里钉 get_project_context 的出口契约 (各自函数的契约).
    """
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as exc:
        get_project_context()

    assert exc.value.code == 1
    assert "Not a gdpm project" in capsys.readouterr().out


def test_get_services_assembles(tmp_path: Path, monkeypatch) -> None:
    """get_services 装配 Store/Manager, 缓存目录来自全局配置 (打桩到 tmp)."""
    monkeypatch.setattr(
        "gdpm.cli.context.read_global_config",
        lambda: SimpleNamespace(cache_dir=str(tmp_path / "cache")),
    )
    ctx = SimpleNamespace(addons_dir=tmp_path / "addons")

    services = get_services(ctx)

    from gdpm.installer.manager import PluginManager
    from gdpm.store.client import StoreClient

    assert isinstance(services.store, StoreClient)
    assert isinstance(services.manager, PluginManager)
    # 注入关系: Manager 持有本 context 的 addons 目录与同一个 store 实例
    assert services.manager._addons == tmp_path / "addons"
    assert services.manager._store is services.store
    assert (tmp_path / "cache").exists()
    asyncio.run(services.store.close())
