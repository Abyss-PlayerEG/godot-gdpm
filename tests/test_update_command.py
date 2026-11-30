"""
gdpm update 命令测试.

覆盖版本对比、约束过滤、--check/--latest、发布者解析、本地插件跳过、
下载失败与错误上报; Store/Manager 用内存假实现, 项目文件落在 tmp_path.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

from click.testing import CliRunner

from gdpm.cli.commands.update import update
from gdpm.lockfile.lock import read_lockfile
from gdpm.models.dependency import Dependency

if TYPE_CHECKING:
    from pathlib import Path


class FakeUpdateStore:
    """Store 桩: 按插件返回版本或抛错, 记录调用与关闭次数."""

    def __init__(
        self,
        versions: dict[str, list[dict[str, str]]] | None = None,
        errors: dict[str, Exception] | None = None,
    ) -> None:
        self.versions = versions or {}
        self.errors = errors or {}
        self.calls: list[tuple[str, str]] = []
        self.closed = 0

    async def get_versions(self, publisher: str, slug: str) -> list[dict[str, str]]:
        """返回预置版本列表或抛出注入的错误."""
        self.calls.append((publisher, slug))
        if slug in self.errors:
            raise self.errors[slug]
        return self.versions.get(slug, [])

    async def close(self) -> None:
        """累计关闭次数."""
        self.closed += 1


class FakeUpdateManager:
    """Manager 桩: 记录下载/安装, 可注入下载失败."""

    def __init__(self, tmp_path: Path, download_error: Exception | None = None) -> None:
        self.tmp_path = tmp_path
        self.download_error = download_error
        self.downloads: list[tuple[str, str, str]] = []
        self.installed: list[str] = []

    async def download(
        self, publisher: str, name: str, version: str
    ) -> tuple[Path, str]:
        """记录下载请求并返回占位 zip."""
        self.downloads.append((publisher, name, version))
        if self.download_error:
            raise self.download_error
        zip_path = self.tmp_path / "_zips" / f"{name}.zip"
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        zip_path.write_bytes(b"fake-zip")
        return zip_path, version

    def install_from_zip(
        self, zip_path: Path, name: str, publisher: str
    ) -> dict[str, object]:
        """记录安装调用."""
        del zip_path, publisher
        self.installed.append(name)
        return {}


def _dep(
    name: str,
    *,
    publisher: str = "pub",
    constraint: str = "^1.0.0",
    local: bool = False,
) -> Dependency:
    """构造依赖样例, publisher 为空时走 Store 解析."""
    return Dependency.from_spec(
        name, constraint, publisher_slug=publisher, is_local=local
    )


def _invoke(
    monkeypatch,
    tmp_path: Path,
    *,
    deps: dict[str, Dependency] | None = None,
    lock_map: dict | None = None,
    versions: dict[str, list[dict[str, str]]] | None = None,
    store_errors: dict[str, Exception] | None = None,
    download_error: Exception | None = None,
    resolve_result: SimpleNamespace | None = None,
    args: tuple[str, ...] = (),
) -> tuple[object, FakeUpdateManager, FakeUpdateStore]:
    """打桩上下文与服务后执行 update, 返回结果与桩实例."""
    ctx = SimpleNamespace(
        root=tmp_path,
        all_deps=deps or {},
        lock_map=lock_map or {},
        lock_path=tmp_path / "gdpm.lock",
        addons_dir=tmp_path / "addons",
    )
    store = FakeUpdateStore(versions=versions, errors=store_errors)
    manager = FakeUpdateManager(tmp_path, download_error=download_error)

    async def _resolve(_store: object, _name: str) -> SimpleNamespace:
        assert resolve_result is not None
        return resolve_result

    monkeypatch.setattr("gdpm.cli.commands.update.get_project_context", lambda: ctx)
    monkeypatch.setattr(
        "gdpm.cli.commands.update.get_services",
        lambda _ctx: SimpleNamespace(store=store, manager=manager),
    )
    if resolve_result is not None:
        monkeypatch.setattr("gdpm.store.utils.resolve_publisher", _resolve)

    result = CliRunner().invoke(update, list(args))
    return result, manager, store


def test_update_all_up_to_date(monkeypatch, tmp_path) -> None:
    """当前版本即最新时报告无更新."""
    from gdpm.models.lock import LockEntry

    deps = {"alpha": _dep("alpha")}
    lock = {
        "alpha": LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha")
    }
    result, manager, store = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        lock_map=lock,
        versions={"alpha": [{"version": "v1.0.0"}]},
    )

    assert result.exit_code == 0, result.output
    assert "All plugins are up to date." in result.output
    assert manager.downloads == []
    assert store.closed == 1


def test_update_check_previews_without_apply(monkeypatch, tmp_path) -> None:
    """--check 列出可用更新但不下载不写锁."""
    from gdpm.models.lock import LockEntry

    deps = {"alpha": _dep("alpha")}
    lock = {
        "alpha": LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha")
    }
    result, manager, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        lock_map=lock,
        versions={"alpha": [{"version": "v1.1.0"}]},
        args=("--check",),
    )

    assert result.exit_code == 0, result.output
    assert "1 update(s) available:" in result.output
    assert "alpha  1.0.0 → v1.1.0" in result.output
    assert "Dry run complete." in result.output
    assert manager.downloads == []
    assert not (tmp_path / "gdpm.lock").exists()


def test_update_applies_and_writes_lock(monkeypatch, tmp_path) -> None:
    """应用更新: 下载安装并写入新版本锁."""
    from gdpm.models.lock import LockEntry

    deps = {"alpha": _dep("alpha")}
    lock = {
        "alpha": LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha")
    }
    result, manager, store = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        lock_map=lock,
        versions={"alpha": [{"version": "v1.1.0"}]},
    )

    assert result.exit_code == 0, result.output
    assert manager.downloads == [("pub", "alpha", "1.1.0")]
    assert manager.installed == ["alpha"]
    assert "Updated alpha v1.1.0" in result.output
    assert "Updated 1 plugin(s)" in result.output
    assert store.closed == 2
    entries = {e.name: e for e in read_lockfile(tmp_path / "gdpm.lock")}
    assert entries["alpha"].version == "v1.1.0"
    assert entries["alpha"].source == "store+pub/alpha"


def test_update_specific_plugin_not_in_deps(monkeypatch, tmp_path) -> None:
    """命令行指定的插件不在依赖中时上报错误."""
    result, _, _ = _invoke(monkeypatch, tmp_path, deps={}, args=("ghost/",))

    assert result.exit_code == 0, result.output
    assert "Plugin 'ghost' not in dependencies" in result.output
    assert "up to date" not in result.output


def test_update_skips_local_plugin(monkeypatch, tmp_path) -> None:
    """本地插件跳过查询."""
    deps = {"alpha": _dep("alpha", local=True)}
    result, manager, _ = _invoke(monkeypatch, tmp_path, deps=deps)

    assert result.exit_code == 0, result.output
    assert "Skipping alpha (local plugin)" in result.output
    assert manager.downloads == []


def test_update_resolves_publisher_when_missing(monkeypatch, tmp_path) -> None:
    """无 publisher_slug 时经 Store 解析发布者."""
    from gdpm.models.lock import LockEntry

    deps = {"alpha": _dep("alpha", publisher="")}
    lock = {
        "alpha": LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha")
    }
    result, _, store = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        lock_map=lock,
        versions={"alpha": [{"version": "v1.1.0"}]},
        resolve_result=SimpleNamespace(found=True, publisher="pubx", error=""),
        args=("--check",),
    )

    assert result.exit_code == 0, result.output
    assert store.calls == [("pubx", "alpha")]
    assert "1 update(s) available:" in result.output


def test_update_resolve_not_found_reports_error(monkeypatch, tmp_path) -> None:
    """Store 查无发布者时上报错误且不称已最新."""
    deps = {"alpha": _dep("alpha", publisher="")}
    result, _, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        resolve_result=SimpleNamespace(found=False, publisher="", error="No publisher"),
    )

    assert result.exit_code == 0, result.output
    assert "No publisher" in result.output
    assert "up to date" not in result.output


def test_update_fetch_failure_reports_error(monkeypatch, tmp_path) -> None:
    """版本查询失败必须上报, 不得伪装成已最新."""
    deps = {"alpha": _dep("alpha")}
    result, _, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        store_errors={"alpha": RuntimeError("network down")},
    )

    assert result.exit_code == 0, result.output
    assert "Failed to fetch versions for 'alpha': network down" in result.output
    assert "up to date" not in result.output


def test_update_no_versions_found(monkeypatch, tmp_path) -> None:
    """版本列表为空时上报错误."""
    deps = {"alpha": _dep("alpha")}
    result, _, _ = _invoke(monkeypatch, tmp_path, deps=deps, versions={"alpha": []})

    assert "No versions found for 'alpha'" in result.output
    assert "up to date" not in result.output


def test_update_no_compatible_version(monkeypatch, tmp_path) -> None:
    """无满足约束的版本时上报错误."""
    deps = {"alpha": _dep("alpha", constraint="^1.0.0")}
    result, _, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        versions={"alpha": [{"version": "v2.0.0"}]},
    )

    assert "No compatible version for 'alpha'" in result.output
    assert "up to date" not in result.output


def test_update_latest_ignores_constraint(monkeypatch, tmp_path) -> None:
    """--latest 跳过约束直接选最新版."""
    deps = {"alpha": _dep("alpha", constraint="^1.0.0")}
    result, manager, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        versions={"alpha": [{"version": "v2.0.0"}]},
        args=("--latest",),
    )

    assert result.exit_code == 0, result.output
    assert manager.downloads == [("pub", "alpha", "2.0.0")]
    assert "Updated 1 plugin(s)" in result.output


def test_update_download_failure_reports_error(monkeypatch, tmp_path) -> None:
    """应用阶段下载失败时逐条上报且不写锁."""
    from gdpm.models.lock import LockEntry

    deps = {"alpha": _dep("alpha")}
    lock = {
        "alpha": LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha")
    }
    result, _, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        lock_map=lock,
        versions={"alpha": [{"version": "v1.1.0"}]},
        download_error=RuntimeError("dl fail"),
    )

    assert result.exit_code == 0, result.output
    assert "Failed to update alpha: dl fail" in result.output
    assert "Updated 1 plugin(s)" not in result.output
    assert not (tmp_path / "gdpm.lock").exists()
