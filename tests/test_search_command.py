"""
gdpm search 命令测试.

覆盖结果渲染、模板过滤 (--all)、项目 Godot 配置联动、JSON 输出、
版本查询失败降级与店家内容 markup 转义; Store 用内存假实现.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING

from click.testing import CliRunner

from gdpm.cli.commands.search import search
from gdpm.config.project import ProjectConfig, write_project_config

if TYPE_CHECKING:
    from pathlib import Path


class FakeSearchClient:
    """Store 桩: 预置搜索结果与按插件的版本数据, 记录调用."""

    def __init__(
        self,
        results: list[SimpleNamespace] | None = None,
        versions: dict[tuple[str, str], list[dict[str, str]]] | None = None,
        version_error: Exception | None = None,
    ) -> None:
        self.results = results or []
        self.versions = versions or {}
        self.version_error = version_error
        self.search_calls: list[tuple[str, int, str, bool]] = []
        self.version_calls: list[tuple[str, str]] = []
        self.closed = False

    async def search(
        self,
        query: str,
        *,
        limit: int = 20,
        sort: str = "relevance",
        include_projects: bool = False,
    ) -> list[SimpleNamespace]:
        """返回预置搜索结果."""
        self.search_calls.append((query, limit, sort, include_projects))
        return self.results

    async def get_versions(self, publisher: str, slug: str) -> list[dict[str, str]]:
        """返回预置版本列表或抛出注入的错误."""
        self.version_calls.append((publisher, slug))
        if self.version_error:
            raise self.version_error
        return self.versions.get((publisher, slug), [])

    async def close(self) -> None:
        """记录关闭状态."""
        self.closed = True


def _plugin(
    slug: str,
    *,
    publisher: str = "pub",
    name: str | None = None,
    description: str = "A helpful plugin.",
    tags: list[str] | None = None,
) -> SimpleNamespace:
    """构造搜索结果样例."""
    return SimpleNamespace(
        slug=slug,
        name=name or slug,
        description=description,
        author="someone",
        license="MIT",
        tags=tags or ["addon"],
        stars=5,
        store_url=f"https://store.example/{slug}",
        publisher_slug=publisher,
    )


def _write_config(tmp_path: Path, godot: str = "4.7") -> None:
    """写入带 Godot 版本的 gdproject.toml."""
    config = ProjectConfig(name="proj", godot=godot)
    write_project_config(config, tmp_path / "gdproject.toml")


def _invoke(
    monkeypatch,
    tmp_path: Path,
    client: FakeSearchClient,
    args: tuple[str, ...],
) -> object:
    """打桩 Store 与项目根后执行 search, 返回 CliRunner 结果."""
    monkeypatch.setattr("gdpm.cli.commands.search.StoreClient", lambda: client)
    monkeypatch.setattr("gdpm.cli.common.find_project_root", lambda: tmp_path)
    return CliRunner().invoke(search, list(args))


def test_search_no_results(monkeypatch, tmp_path) -> None:
    """无结果时提示并关闭客户端."""
    client = FakeSearchClient(results=[])
    result = _invoke(monkeypatch, tmp_path, client, ("mcp",))

    assert result.exit_code == 0, result.output
    assert "No results found for mcp" in result.output
    assert client.search_calls == [("mcp", 20, "relevance", False)]
    assert client.closed is True


def test_search_renders_results_with_project_config(monkeypatch, tmp_path) -> None:
    """有项目配置时渲染结果、版本与安装命令."""
    _write_config(tmp_path, godot="4.7")
    client = FakeSearchClient(
        results=[_plugin("alpha")],
        versions={
            ("pub", "alpha"): [
                {
                    "version": "1.2.0",
                    "min_godot_version": "4.2",
                    "max_godot_version": "",
                }
            ]
        },
    )
    result = _invoke(
        monkeypatch,
        tmp_path,
        client,
        ("alpha", "--limit", "5", "--sort", "updated_desc"),
    )

    assert result.exit_code == 0, result.output
    assert client.search_calls == [("alpha", 5, "updated_desc", False)]
    assert client.version_calls == [("pub", "alpha")]
    assert "Search results for alpha (1 found):" in result.output
    assert "A helpful plugin." in result.output
    assert "v1.2.0" in result.output
    assert "✓ Compatible" in result.output
    assert "gdpm add pub/alpha" in result.output
    assert client.closed is True


def test_search_without_project_config_hides_add_command(monkeypatch, tmp_path) -> None:
    """无项目配置时不显示安装命令与兼容性标记."""
    client = FakeSearchClient(
        results=[_plugin("alpha")],
        versions={("pub", "alpha"): [{"version": "1.2.0"}]},
    )
    result = _invoke(monkeypatch, tmp_path, client, ("alpha",))

    assert result.exit_code == 0, result.output
    assert "gdpm add" not in result.output
    assert "Compatible" not in result.output
    assert "alpha" in result.output


def test_search_invalid_config_falls_back(monkeypatch, tmp_path) -> None:
    """gdproject.toml 损坏时静默回退, 不中断搜索."""
    (tmp_path / "gdproject.toml").write_text("not [valid toml", encoding="utf-8")
    client = FakeSearchClient(results=[_plugin("alpha")])
    result = _invoke(monkeypatch, tmp_path, client, ("alpha",))

    assert result.exit_code == 0, result.output
    assert "alpha" in result.output
    assert "gdpm add" not in result.output


def test_search_filters_templates_by_default(monkeypatch, tmp_path) -> None:
    """默认过滤模板类插件."""
    client = FakeSearchClient(
        results=[
            _plugin("starter", tags=["Template"]),
            _plugin("alpha"),
        ],
    )
    result = _invoke(monkeypatch, tmp_path, client, ("query",))

    assert result.exit_code == 0, result.output
    assert "alpha" in result.output
    assert "starter" not in result.output
    assert "(1 found)" in result.output


def test_search_all_includes_templates(monkeypatch, tmp_path) -> None:
    """--all 展示模板并标注不可安装."""
    client = FakeSearchClient(
        results=[
            _plugin("starter", tags=["Template"]),
            _plugin("alpha"),
        ],
    )
    result = _invoke(monkeypatch, tmp_path, client, ("query", "--all"))

    assert result.exit_code == 0, result.output
    assert "starter" in result.output
    assert "Project template - not installable as addon" in result.output
    assert "(2 found)" in result.output


def test_search_json_output(monkeypatch, tmp_path) -> None:
    """--json 输出结构化结果列表."""
    client = FakeSearchClient(results=[_plugin("alpha")])
    result = _invoke(monkeypatch, tmp_path, client, ("alpha", "--json"))

    assert result.exit_code == 0, result.output
    rows = json.loads(result.output)
    assert [r["slug"] for r in rows] == ["alpha"]
    assert rows[0]["license"] == "MIT"
    assert client.version_calls == []


def test_search_version_query_failure_tolerated(monkeypatch, tmp_path) -> None:
    """版本查询失败时仍渲染插件本体."""
    _write_config(tmp_path)
    client = FakeSearchClient(
        results=[_plugin("alpha")],
        version_error=RuntimeError("network down"),
    )
    result = _invoke(monkeypatch, tmp_path, client, ("alpha",))

    assert result.exit_code == 0, result.output
    assert "alpha" in result.output
    assert "Compatible" not in result.output
    assert "gdpm add pub/alpha" in result.output


def test_search_escapes_markup_in_content(monkeypatch, tmp_path) -> None:
    """店家内容中的方括号按字面显示, 不被 Rich 标记吞掉."""
    client = FakeSearchClient(
        results=[
            _plugin(
                "brackets",
                name="[demo] Tools",
                description="Adds [stable] mode.",
                tags=["[demo]"],
            )
        ],
    )
    result = _invoke(monkeypatch, tmp_path, client, ("brackets",))

    assert result.exit_code == 0, result.output
    assert "[demo] Tools" in result.output
    assert "[stable] mode." in result.output
    assert "Tags: [demo]" in result.output
