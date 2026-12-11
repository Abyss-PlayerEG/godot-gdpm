"""
gdpm status 命令测试.

覆盖空项目提示、插件过滤、版本对比 (最新/可更新/本地/无锁)、
查询失败降级与 JSON 输出; Store 用内存假实现, 项目文件落在 tmp_path.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING

from click.testing import CliRunner

from gdpm.cli.commands.status import status
from gdpm.models.lock import LockEntry

if TYPE_CHECKING:
    from pathlib import Path


class FakeStatusStore:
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


def _addon(tmp_path: Path, slug: str, source: str) -> None:
    """在 addons/ 下创建带 tag.gdpm 的插件目录."""
    plugin_dir = tmp_path / "addons" / slug
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "tag.gdpm").write_text(source, encoding="utf-8")


def _invoke(
    monkeypatch,
    tmp_path: Path,
    *,
    lock_map: dict[str, LockEntry] | None = None,
    versions: dict[str, list[dict[str, str]]] | None = None,
    store_errors: dict[str, Exception] | None = None,
    args: tuple[str, ...] = (),
) -> tuple[object, FakeStatusStore]:
    """打桩上下文与 Store 后执行 status, 返回结果与桩实例."""
    ctx = SimpleNamespace(
        root=tmp_path,
        addons_dir=tmp_path / "addons",
        lock_map=lock_map or {},
    )
    store = FakeStatusStore(versions=versions, errors=store_errors)

    monkeypatch.setattr("gdpm.cli.commands.status.get_project_context", lambda: ctx)
    monkeypatch.setattr("gdpm.cli.commands.status.StoreClient", lambda: store)

    result = CliRunner().invoke(status, list(args))
    return result, store


def test_status_no_plugins(monkeypatch, tmp_path) -> None:
    """addons/ 为空时提示无插件."""
    result, store = _invoke(monkeypatch, tmp_path)

    assert result.exit_code == 0, result.output
    assert "No plugins installed." in result.output
    assert store.closed == 0


def test_status_filter_not_installed(monkeypatch, tmp_path) -> None:
    """指定未安装插件时提示."""
    _addon(tmp_path, "alpha", "store+pub/alpha")
    result, _ = _invoke(monkeypatch, tmp_path, args=("beta",))

    assert "Plugin 'beta' not installed." in result.output


def test_status_up_to_date_and_available_updates(monkeypatch, tmp_path) -> None:
    """已最新与可更新插件分别标注, 并给出更新提示."""
    _addon(tmp_path, "alpha", "store+pub/alpha")
    _addon(tmp_path, "beta", "store+pubx/beta")
    lock = {
        "alpha": LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha"),
        "beta": LockEntry(name="beta", version="v1.0.0", source="store+pubx/beta"),
    }
    result, store = _invoke(
        monkeypatch,
        tmp_path,
        lock_map=lock,
        versions={
            "alpha": [{"version": "v1.0.0"}],
            "beta": [{"version": "v2.0.0"}],
        },
    )

    assert result.exit_code == 0, result.output
    assert store.calls == [("pub", "alpha"), ("pubx", "beta")]
    assert "Plugin status (2):" in result.output
    assert "Up to date" in result.output
    assert "⬆ v2.0.0" in result.output
    assert "1 update(s) available." in result.output
    assert store.closed == 1


def test_status_local_plugin_skips_store(monkeypatch, tmp_path) -> None:
    """本地插件直接标注 Local, 不查询 Store."""
    _addon(tmp_path, "gamma", "local+gamma")
    result, store = _invoke(monkeypatch, tmp_path)

    assert result.exit_code == 0, result.output
    assert "Local" in result.output
    assert store.calls == []
    assert store.closed == 1


def test_status_fetch_failure_degrades(monkeypatch, tmp_path) -> None:
    """查询失败时提示并降级为按当前版本比较."""
    _addon(tmp_path, "alpha", "store+pub/alpha")
    lock = {
        "alpha": LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha"),
    }
    result, _ = _invoke(
        monkeypatch,
        tmp_path,
        lock_map=lock,
        store_errors={"alpha": RuntimeError("network down")},
    )

    assert result.exit_code == 0, result.output
    assert "Failed to fetch versions for alpha: network down" in result.output
    assert "Up to date" in result.output


def test_status_json_output(monkeypatch, tmp_path) -> None:
    """--json 输出结构化状态列表."""
    _addon(tmp_path, "alpha", "store+pub/alpha")
    lock = {
        "alpha": LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha"),
    }
    result, _ = _invoke(
        monkeypatch,
        tmp_path,
        lock_map=lock,
        versions={"alpha": [{"version": "v1.0.0"}]},
        args=("--json",),
    )

    assert result.exit_code == 0, result.output
    rows = json.loads(result.output)
    assert rows == [
        {
            "slug": "alpha",
            "version": "v1.0.0",
            "latest": "v1.0.0",
            "status": "✓ Up to date",
        }
    ]


def test_status_without_lock_entry(monkeypatch, tmp_path) -> None:
    """有标记但锁缺失时按 '?' 版本处理."""
    _addon(tmp_path, "alpha", "store+pub/alpha")
    result, store = _invoke(monkeypatch, tmp_path, args=("--json",))

    assert result.exit_code == 0, result.output
    assert store.calls == [("pub", "alpha")]
    rows = json.loads(result.output)
    assert rows[0]["version"] == "?"
    assert rows[0]["status"] == "✓ Up to date"
