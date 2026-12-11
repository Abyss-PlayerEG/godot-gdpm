"""
gdpm sync 命令测试.

覆盖 dry-run 预览、本地插件释放、多余插件移除、下载失败与 Store 未找到
分支; Store/Manager 用内存假实现, 项目文件全部落在 tmp_path.
"""

from __future__ import annotations

import zipfile
from types import SimpleNamespace
from typing import TYPE_CHECKING

from click.testing import CliRunner, Result

from gdpm.cli.commands.sync import sync
from gdpm.lockfile.lock import read_lockfile, write_lockfile
from gdpm.models.dependency import Dependency
from gdpm.models.lock import LockEntry

if TYPE_CHECKING:
    from pathlib import Path


class FakeSyncManager:
    """Manager 桩: 记录下载/安装/移除调用, 可注入下载/安装失败."""

    install_error: Exception | None = None  # 类属性, monkeypatch 注入

    def __init__(self, tmp_path: Path, download_error: Exception | None = None) -> None:
        self.tmp_path = tmp_path
        self.download_error = download_error
        self.downloaded: list[tuple[str, str]] = []
        self.installed: list[tuple[str, str, str]] = []
        self.removed: list[str] = []

    async def download(
        self,
        publisher: str,
        name: str,
        version: str,
        *,
        on_progress: object = None,
        use_cache: bool = True,
    ) -> tuple[Path, str]:
        """记录下载请求并返回占位 zip 路径与版本."""
        del on_progress, use_cache
        self.downloaded.append((publisher, name))
        if self.download_error:
            raise self.download_error
        zip_path = self.tmp_path / "_zips" / f"{name}.zip"
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        zip_path.write_bytes(b"fake-zip")
        return zip_path, version or "3.2.1"

    def install_from_zip(
        self, zip_path: Path, name: str, publisher: str, dest_path: str = ""
    ) -> dict[str, object]:
        """记录安装调用."""
        del zip_path
        if FakeSyncManager.install_error:
            raise FakeSyncManager.install_error
        self.installed.append((name, publisher, dest_path))
        return {}

    def remove(self, name: str) -> None:
        """记录移除调用."""
        self.removed.append(name)


# pylint: disable-next=too-few-public-methods
class FakeSyncStore:
    """Store 桩: 仅提供可等待的 close."""

    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        """记录关闭状态."""
        self.closed = True


def _ctx(
    tmp_path: Path,
    *,
    deps: dict[str, Dependency],
    lock_map: dict[str, LockEntry],
    tags: dict[str, str],
) -> SimpleNamespace:
    """构造临时项目上下文与 addons/ 下的 tag 标记."""
    addons_dir = tmp_path / "addons"
    for dirname, source in tags.items():
        plugin_dir = addons_dir / dirname
        plugin_dir.mkdir(parents=True, exist_ok=True)
        (plugin_dir / "tag.gdpm").write_text(source, encoding="utf-8")
    return SimpleNamespace(
        root=tmp_path,
        addons_dir=addons_dir,
        lock_path=tmp_path / "gdpm.lock",
        lock_map=lock_map,
        all_deps=deps,
    )


def _invoke(
    monkeypatch,
    tmp_path: Path,
    *,
    deps: dict[str, Dependency] | None = None,
    lock_map: dict[str, LockEntry] | None = None,
    tags: dict[str, str] | None = None,
    download_error: Exception | None = None,
    resolve_result: SimpleNamespace | None = None,
    args: tuple[str, ...] = (),
) -> tuple[Result, FakeSyncManager, FakeSyncStore]:
    """打桩上下文与服务后执行 sync, 返回结果与桩实例."""
    ctx = _ctx(
        tmp_path,
        deps=deps or {},
        lock_map=lock_map or {},
        tags=tags or {},
    )
    manager = FakeSyncManager(tmp_path, download_error=download_error)
    store = FakeSyncStore()

    async def _resolve(_store: object, _name: str) -> SimpleNamespace:
        assert resolve_result is not None
        return resolve_result

    monkeypatch.setattr("gdpm.cli.commands.sync.get_project_context", lambda: ctx)
    monkeypatch.setattr(
        "gdpm.cli.commands.sync.get_services",
        lambda _ctx: SimpleNamespace(store=store, manager=manager),
    )
    monkeypatch.setattr(
        "gdpm.cli.commands.sync.read_global_config",
        lambda: SimpleNamespace(parallel_downloads=2),
    )
    if resolve_result is not None:
        monkeypatch.setattr("gdpm.cli.commands.sync.resolve_publisher", _resolve)

    result = CliRunner().invoke(sync, list(args))
    return result, manager, store


def _alpha_online() -> Dependency:
    """在线依赖样例."""
    return Dependency.from_spec("alpha", "^1.0.0")


def _alpha_lock(version: str = "v1.0.0") -> LockEntry:
    """商店锁条目样例."""
    return LockEntry(name="alpha", version=version, source="store+pub/alpha")


def test_frozen_without_lock_file_exits(monkeypatch, tmp_path) -> None:
    """--frozen 且无锁文件时报错退出."""
    result, _, _ = _invoke(monkeypatch, tmp_path, args=("--frozen",))

    assert result.exit_code == 1
    assert "No lock file found" in result.output


def test_up_to_date_when_nothing_to_do(monkeypatch, tmp_path) -> None:
    """无依赖且无插件时直接报无事可做."""
    result, manager, _ = _invoke(monkeypatch, tmp_path)

    assert result.exit_code == 0
    assert "Everything is up to date" in result.output
    assert manager.downloaded == []


def test_local_installed_tag_reports_up_to_date(monkeypatch, tmp_path) -> None:
    """本地依赖已带标记时不触发下载."""
    deps = {"alpha": Dependency.from_spec("alpha", "*", is_local=True)}
    result, manager, _ = _invoke(
        monkeypatch, tmp_path, deps=deps, tags={"alpha": "local+alpha"}
    )

    assert "Everything is up to date" in result.output
    assert manager.downloaded == []


def test_dry_run_previews_install_and_remove(monkeypatch, tmp_path) -> None:
    """--check 预览安装与移除且不改动任何文件."""
    deps = {"alpha": _alpha_online()}
    result, manager, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        lock_map={"alpha": _alpha_lock()},
        tags={"extra": "store+pub/extra"},
        args=("--check",),
    )

    assert result.exit_code == 0
    assert "Would install: alpha v1.0.0" in result.output
    assert "Would remove:  extra" in result.output
    assert "1 install, 1 remove, 0 local." in result.output
    assert manager.installed == []
    assert manager.removed == []
    assert (tmp_path / "addons" / "extra").exists()
    assert not (tmp_path / "gdpm.lock").exists()


def test_dry_run_previews_missing_local(monkeypatch, tmp_path) -> None:
    """--check 预览缺失的本地插件释放."""
    deps = {"alpha": Dependency.from_spec("alpha", "*", is_local=True)}
    result, manager, _ = _invoke(monkeypatch, tmp_path, deps=deps, args=("--check",))

    assert "Would sync local: alpha" in result.output
    assert "0 install, 0 remove, 1 local." in result.output
    assert manager.downloaded == []
    assert not (tmp_path / "gdpm.lock").exists()


def test_releases_missing_local_plugin(monkeypatch, tmp_path) -> None:
    """本地依赖缺失时从 gdpm-local/ 释放并写入锁."""
    local_dir = tmp_path / "gdpm-local"
    local_dir.mkdir()
    with zipfile.ZipFile(local_dir / "alpha.zip", "w") as zf:
        zf.writestr("alpha/plugin.cfg", "")

    deps = {"alpha": Dependency.from_spec("alpha", "*", is_local=True)}
    result, manager, _ = _invoke(monkeypatch, tmp_path, deps=deps)

    assert result.exit_code == 0, result.output
    assert "Synced 1 local plugin(s)" in result.output
    assert manager.downloaded == []
    tag_path = tmp_path / "addons" / "alpha" / "tag.gdpm"
    assert tag_path.read_text(encoding="utf-8") == "local+alpha"
    # 核心副作用是"释放": 解压产物必须真实存在 (只 mkdir+写 tag 不算)
    assert (tmp_path / "addons" / "alpha" / "alpha" / "plugin.cfg").exists()
    entries = read_lockfile(tmp_path / "gdpm.lock")
    assert [(e.name, e.version, e.source) for e in entries] == [
        ("alpha", "local", "local")
    ]
    assert "Sync complete: 1 installed" in result.output


def test_sync_installs_missing_and_removes_extra(monkeypatch, tmp_path) -> None:
    """主链路: 下载安装缺失插件, 移除多余插件并更新锁."""
    deps = {"alpha": _alpha_online()}
    result, manager, store = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        lock_map={"alpha": _alpha_lock()},
        tags={"extra": "store+pub/extra"},
    )

    assert result.exit_code == 0, result.output
    assert manager.downloaded == [("pub", "alpha")]
    assert manager.installed == [("alpha", "pub", "")]
    assert manager.removed == ["extra"]
    assert "Installed alpha 1.0.0" in result.output
    assert "Removed extra" in result.output
    assert "Sync complete: 1 installed, 1 removed" in result.output
    assert store.closed is True
    entries = {e.name: e for e in read_lockfile(tmp_path / "gdpm.lock")}
    assert entries["alpha"].version == "1.0.0"
    assert entries["alpha"].source == "store+pub/alpha"
    assert "extra" not in entries


def test_removes_extra_without_downloads(monkeypatch, tmp_path) -> None:
    """仅移除场景不因缺少下载分支而崩溃."""
    result, manager, _ = _invoke(
        monkeypatch, tmp_path, tags={"extra": "store+pub/extra"}
    )

    assert result.exit_code == 0, result.output
    assert manager.removed == ["extra"]
    assert "Removed extra" in result.output
    assert "Sync complete: 1 removed" in result.output


def test_download_failure_reports_error(monkeypatch, tmp_path) -> None:
    """下载失败计入 errors 且不写锁."""
    deps = {"alpha": _alpha_online()}
    result, manager, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        lock_map={"alpha": _alpha_lock()},
        download_error=RuntimeError("boom"),
    )

    assert result.exit_code == 0, result.output
    assert "Failed to download alpha" in result.output
    assert "1 errors" in result.output
    assert manager.installed == []
    assert not (tmp_path / "gdpm.lock").exists()


def test_unlocked_dep_resolves_publisher(monkeypatch, tmp_path) -> None:
    """锁中缺失的依赖经 Store 解析发布者后下载."""
    deps = {"beta": Dependency.from_spec("beta", "^2.0.0")}
    result, manager, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        resolve_result=SimpleNamespace(found=True, publisher="pubx"),
    )

    assert result.exit_code == 0, result.output
    assert manager.downloaded == [("pubx", "beta")]
    assert manager.installed == [("beta", "pubx", "")]
    entries = {e.name: e for e in read_lockfile(tmp_path / "gdpm.lock")}
    assert entries["beta"].version == "3.2.1"
    assert entries["beta"].source == "store+pubx/beta"


def test_store_not_found_reports_error(monkeypatch, tmp_path) -> None:
    """Store 查无此插件时计入 errors 且不下载."""
    deps = {"beta": Dependency.from_spec("beta", "^2.0.0")}
    result, manager, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        resolve_result=SimpleNamespace(found=False, publisher=""),
    )

    assert result.exit_code == 0, result.output
    assert "Plugin 'beta' not found in Store" in result.output
    assert "1 errors" in result.output
    assert manager.downloaded == []


def test_frozen_skips_lock_rewrite(monkeypatch, tmp_path) -> None:
    """--frozen 安装照常但锁文件字节零改动 (CI 场景锁必须不可变)."""
    deps = {"alpha": _alpha_online()}
    lock_entry = _alpha_lock()
    write_lockfile([lock_entry], tmp_path / "gdpm.lock")
    before = (tmp_path / "gdpm.lock").read_bytes()

    result, manager, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        lock_map={"alpha": lock_entry},
        args=("--frozen",),
    )

    assert result.exit_code == 0, result.output
    assert manager.downloaded == [("pub", "alpha")]
    assert "Installed alpha 1.0.0" in result.output
    assert (tmp_path / "gdpm.lock").read_bytes() == before


def test_sync_install_failure_reports_error(monkeypatch, tmp_path) -> None:
    """install_from_zip 失败: 计入 errors 且不写锁 (241-242 分支)."""
    deps = {"alpha": _alpha_online()}
    monkeypatch.setattr(FakeSyncManager, "install_error", RuntimeError("bad zip"))

    result, manager, _ = _invoke(
        monkeypatch, tmp_path, deps=deps, lock_map={"alpha": _alpha_lock()}
    )

    assert result.exit_code == 0, result.output
    assert manager.downloaded == [("pub", "alpha")]
    assert "Failed to install alpha: bad zip" in result.output
    assert "1 errors" in result.output
    assert not (tmp_path / "gdpm.lock").exists()
