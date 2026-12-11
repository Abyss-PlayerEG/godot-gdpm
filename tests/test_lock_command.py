"""
gdpm lock 命令测试.

覆盖本地/在线依赖解析、发布者解析、各类解析错误、空依赖提示,
以及 --check 对账模式 (一致/过期/解析失败的退出码).
"""

from __future__ import annotations

from types import SimpleNamespace

from click.testing import CliRunner

from gdpm.cli.commands.lock import lock
from gdpm.lockfile.lock import read_lockfile, write_lockfile
from gdpm.models.dependency import Dependency
from gdpm.models.lock import LockEntry


class FakeLockStore:
    """Store 桩: 按插件返回版本, 记录调用与关闭."""

    def __init__(self, versions: dict[str, list[dict[str, str]]] | None = None) -> None:
        self.versions = versions or {}
        self.calls: list[tuple[str, str]] = []
        self.closed = False

    async def get_versions(self, publisher: str, slug: str) -> list[dict[str, str]]:
        """返回预置版本列表."""
        self.calls.append((publisher, slug))
        return self.versions.get(slug, [])

    async def close(self) -> None:
        """记录关闭状态."""
        self.closed = True


def _invoke(
    monkeypatch,
    tmp_path,
    *,
    deps: dict[str, Dependency] | None = None,
    versions: dict[str, list[dict[str, str]]] | None = None,
    resolve_result: SimpleNamespace | None = None,
    args: tuple[str, ...] = (),
) -> tuple[object, FakeLockStore]:
    """打桩上下文与 Store 后执行 lock, 返回结果与桩."""
    ctx = SimpleNamespace(
        root=tmp_path,
        all_deps=deps or {},
        lock_path=tmp_path / "gdpm.lock",
        addons_dir=tmp_path / "addons",
    )
    store = FakeLockStore(versions=versions)

    async def _resolve(_store: object, _name: str) -> SimpleNamespace:
        assert resolve_result is not None
        return resolve_result

    monkeypatch.setattr("gdpm.cli.commands.lock.get_project_context", lambda: ctx)
    monkeypatch.setattr("gdpm.store.client.StoreClient", lambda: store)
    if resolve_result is not None:
        monkeypatch.setattr("gdpm.cli.commands.lock.resolve_publisher", _resolve)

    result = CliRunner().invoke(lock, list(args))
    return result, store


def test_lock_local_and_store_entries(monkeypatch, tmp_path) -> None:
    """本地依赖直接入锁, 在线依赖按约束匹配版本后入锁."""
    deps = {
        "gamma": Dependency.from_spec("gamma", "*", is_local=True),
        "alpha": Dependency.from_spec("alpha", "^1.0.0", publisher_slug="pub"),
    }
    result, store = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        versions={"alpha": [{"version": "v1.0.0"}]},
    )

    assert result.exit_code == 0, result.output
    assert "gamma (local)" in result.output
    assert "alpha v1.0.0" in result.output
    assert "Lock file updated: 2 packages" in result.output
    entries = {e.name: e for e in read_lockfile(tmp_path / "gdpm.lock")}
    assert entries["gamma"].version == "local"
    assert entries["gamma"].source == "local"
    assert entries["alpha"].version == "v1.0.0"
    assert entries["alpha"].source == "store+pub/alpha"
    assert store.closed is True


def test_lock_resolves_publisher_when_missing(monkeypatch, tmp_path) -> None:
    """未指定 publisher 时经商店解析后查询版本."""
    deps = {"alpha": Dependency.from_spec("alpha", "^1.0.0")}
    result, store = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        versions={"alpha": [{"version": "v1.0.0"}]},
        resolve_result=SimpleNamespace(found=True, publisher="pubx", error=""),
    )

    assert result.exit_code == 0, result.output
    assert store.calls == [("pubx", "alpha")]
    entries = read_lockfile(tmp_path / "gdpm.lock")
    assert entries[0].source == "store+pubx/alpha"


def test_lock_resolve_not_found_reports_error(monkeypatch, tmp_path) -> None:
    """发布者解析失败时输出错误且不写锁."""
    deps = {"alpha": Dependency.from_spec("alpha", "^1.0.0")}
    result, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        resolve_result=SimpleNamespace(found=False, publisher="", error="No publisher"),
    )

    assert result.exit_code == 0, result.output
    assert "No publisher" in result.output
    assert "Lock file updated" not in result.output
    assert not (tmp_path / "gdpm.lock").exists()


def test_lock_no_versions_reports_error(monkeypatch, tmp_path) -> None:
    """版本列表为空时输出错误."""
    deps = {"alpha": Dependency.from_spec("alpha", "^1.0.0", publisher_slug="pub")}
    result, _ = _invoke(monkeypatch, tmp_path, deps=deps, versions={"alpha": []})

    assert "No versions found for 'alpha'" in result.output
    assert "Lock file updated" not in result.output
    assert not (tmp_path / "gdpm.lock").exists()


def test_lock_no_matching_version_reports_error(monkeypatch, tmp_path) -> None:
    """无满足约束的版本时输出错误."""
    deps = {"alpha": Dependency.from_spec("alpha", "^1.0.0", publisher_slug="pub")}
    result, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        versions={"alpha": [{"version": "v2.0.0"}]},
    )

    assert "No version of 'alpha' satisfies" in result.output
    assert "Lock file updated" not in result.output
    assert not (tmp_path / "gdpm.lock").exists()


def test_lock_no_dependencies(monkeypatch, tmp_path) -> None:
    """无依赖时提示无需锁定."""
    result, _ = _invoke(monkeypatch, tmp_path, deps={})

    assert result.exit_code == 0, result.output
    assert "No dependencies to lock" in result.output
    assert not (tmp_path / "gdpm.lock").exists()


def test_lock_check_up_to_date(monkeypatch, tmp_path) -> None:
    """--check 且锁与解析一致时报告最新且不重写."""
    deps = {"alpha": Dependency.from_spec("alpha", "^1.0.0", publisher_slug="pub")}
    write_lockfile(
        [LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha")],
        tmp_path / "gdpm.lock",
    )
    before = (tmp_path / "gdpm.lock").read_bytes()
    result, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        versions={"alpha": [{"version": "v1.0.0"}]},
        args=("--check",),
    )

    assert result.exit_code == 0, result.output
    assert "Lock file is up to date." in result.output
    assert "Lock file updated" not in result.output
    assert (tmp_path / "gdpm.lock").read_bytes() == before


def test_lock_check_out_of_date(monkeypatch, tmp_path) -> None:
    """--check 且版本过期时列出差异并退出 1."""
    deps = {"alpha": Dependency.from_spec("alpha", "^1.0.0", publisher_slug="pub")}
    write_lockfile(
        [LockEntry(name="alpha", version="v0.9.0", source="store+pub/alpha")],
        tmp_path / "gdpm.lock",
    )
    result, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        versions={"alpha": [{"version": "v1.0.0"}]},
        args=("--check",),
    )

    assert result.exit_code == 1
    assert "alpha: v0.9.0 → v1.0.0" in result.output
    assert "Lock file is out of date." in result.output


def test_lock_check_missing_lock_file(monkeypatch, tmp_path) -> None:
    """--check 且锁文件不存在时报告过期并退出 1."""
    deps = {"alpha": Dependency.from_spec("alpha", "^1.0.0", publisher_slug="pub")}
    result, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        versions={"alpha": [{"version": "v1.0.0"}]},
        args=("--check",),
    )

    assert result.exit_code == 1
    assert "alpha: missing in lock file" in result.output
    assert not (tmp_path / "gdpm.lock").exists()


def test_lock_check_reports_stale_entry_not_in_deps(monkeypatch, tmp_path) -> None:
    """--check 时锁中多余条目 (依赖已删除) 报告过期."""
    deps: dict[str, Dependency] = {}
    write_lockfile(
        [LockEntry(name="ghost", version="v1.0.0", source="store+pub/ghost")],
        tmp_path / "gdpm.lock",
    )
    result, _ = _invoke(monkeypatch, tmp_path, deps=deps, args=("--check",))

    assert result.exit_code == 1
    assert "ghost: not in dependencies" in result.output


def test_lock_check_with_errors_exits(monkeypatch, tmp_path) -> None:
    """--check 且解析失败时退出 1 (无法确认最新)."""
    deps = {"alpha": Dependency.from_spec("alpha", "^1.0.0")}
    result, _ = _invoke(
        monkeypatch,
        tmp_path,
        deps=deps,
        resolve_result=SimpleNamespace(found=False, publisher="", error="No publisher"),
        args=("--check",),
    )

    assert result.exit_code == 1
    assert "No publisher" in result.output
    assert "up to date" not in result.output


def test_write_lockfile_header_and_order(tmp_path) -> None:
    """write_lockfile 输出字节契约: 自动生成头 + version = 1 + 条目按名称排序."""
    write_lockfile(
        [
            LockEntry(name="zeta", version="v1.0.0", source="store+pub/zeta"),
            LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha"),
        ],
        tmp_path / "gdpm.lock",
    )
    text = (tmp_path / "gdpm.lock").read_text(encoding="utf-8")

    assert text.startswith(
        "# This file is auto-generated by gdpm. Do not edit manually.\nversion = 1\n"
    )
    names = [line for line in text.splitlines() if line.startswith("name = ")]
    assert names == ['name = "alpha"', 'name = "zeta"']
