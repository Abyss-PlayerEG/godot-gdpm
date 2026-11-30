"""
gdpm info 命令测试.

覆盖 publisher/slug 与仅 slug 两种输入、搜索定位/未找到/纠错提示、
查询失败退出、模板提示、可选字段缺失与版本表; Store 用内存假实现.
"""

from __future__ import annotations

from types import SimpleNamespace

from click.testing import CliRunner

from gdpm.cli.commands.info import info


class FakeInfoStore:
    """Store 桩: 预置搜索/详情/版本, 记录调用与关闭."""

    def __init__(
        self,
        search_results: list[SimpleNamespace] | None = None,
        detail: SimpleNamespace | None = None,
        versions: list[dict[str, str]] | None = None,
        detail_error: Exception | None = None,
    ) -> None:
        self.search_results = search_results or []
        self.detail = detail
        self.versions = versions if versions is not None else []
        self.detail_error = detail_error
        self.search_calls: list[str] = []
        self.detail_call: tuple[str, str] | None = None
        self.closed = False

    async def search(self, query: str, limit: int = 20) -> list[SimpleNamespace]:
        """返回预置搜索结果."""
        self.search_calls.append(query)
        return self.search_results

    async def get_plugin(self, publisher: str, slug: str) -> SimpleNamespace:
        """返回插件详情或抛出注入的错误."""
        self.detail_call = (publisher, slug)
        if self.detail_error:
            raise self.detail_error
        assert self.detail is not None
        return self.detail

    async def get_versions(self, publisher: str, slug: str) -> list[dict[str, str]]:
        """返回预置版本列表."""
        del publisher, slug
        return self.versions

    async def close(self) -> None:
        """记录关闭状态."""
        self.closed = True


def _detail(**overrides: object) -> SimpleNamespace:
    """构造完整插件详情样例."""
    fields: dict[str, object] = {
        "name": "Controller Icons",
        "latest_version": "1.2.0",
        "description": "On-screen button icons.",
        "author": "rsubtil",
        "license": "MIT",
        "homepage": "https://example.com",
        "tags": ["addon", "ui"],
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)  # type: ignore[arg-type]


def _plugin(
    slug: str, publisher: str = "pub", tags: list[str] | None = None
) -> SimpleNamespace:
    """构造搜索结果样例."""
    return SimpleNamespace(
        slug=slug,
        publisher_slug=publisher,
        tags=tags or ["addon"],
    )


def _invoke(
    monkeypatch,
    plugin_slug: str,
    store: FakeInfoStore,
) -> object:
    """打桩 Store 后执行 info, 返回 CliRunner 结果."""
    monkeypatch.setattr("gdpm.cli.commands.info.StoreClient", lambda: store)
    return CliRunner().invoke(info, [plugin_slug])


def test_info_with_publisher_path(monkeypatch) -> None:
    """publisher/slug 输入直接查询详情与版本."""
    store = FakeInfoStore(
        detail=_detail(),
        versions=[
            {"version": "1.2.0", "stable": "True", "created": "2025-01-01"},
            {"version": "1.3.0-rc1", "stable": "False", "created": "2025-02-01"},
        ],
    )
    result = _invoke(monkeypatch, "rsubtil/controller-icons", store)

    assert result.exit_code == 0, result.output
    assert store.search_calls == []
    assert store.detail_call == ("rsubtil", "controller-icons")
    assert "Controller Icons" in result.output
    assert "1.2.0" in result.output
    assert "gdpm add rsubtil/controller-icons" in result.output
    assert "Versions:" in result.output
    assert "[stable]" in result.output
    assert "[pre]" in result.output
    assert store.closed is True


def test_info_slug_resolves_via_search(monkeypatch) -> None:
    """仅 slug 输入经搜索定位发布者, 精确匹配优先."""
    store = FakeInfoStore(
        search_results=[
            _plugin("other"),
            _plugin("limbo-ai", publisher="rsubtil"),
        ],
        detail=_detail(name="Limbo AI"),
    )
    result = _invoke(monkeypatch, "limbo-ai", store)

    assert result.exit_code == 0, result.output
    assert store.search_calls == ["limbo-ai"]
    assert store.detail_call == ("rsubtil", "limbo-ai")
    assert "Limbo AI" in result.output


def test_info_not_found_exits(monkeypatch) -> None:
    """搜索无结果时报错退出."""
    store = FakeInfoStore(search_results=[])
    result = _invoke(monkeypatch, "ghost", store)

    assert result.exit_code == 1
    assert "Plugin 'ghost' not found." in result.output
    assert store.closed is True


def test_info_did_you_mean_suggestion(monkeypatch) -> None:
    """搜索无精确匹配时给出纠错提示并退出."""
    store = FakeInfoStore(search_results=[_plugin("limbo-ai")])
    result = _invoke(monkeypatch, "limbo", store)

    assert result.exit_code == 1
    assert "Did you mean: limbo-ai?" in result.output
    assert store.closed is True


def test_info_query_failure_exits(monkeypatch) -> None:
    """详情查询异常时输出错误并退出."""
    store = FakeInfoStore(detail_error=RuntimeError("boom"))
    result = _invoke(monkeypatch, "pub/slug", store)

    assert result.exit_code == 1
    assert "Error: boom" in result.output
    assert store.closed is True


def test_info_template_shows_warning(monkeypatch) -> None:
    """模板类插件显示不可安装提示而非安装命令."""
    store = FakeInfoStore(
        detail=_detail(tags=["Template", "demo"]),
        versions=[],
    )
    result = _invoke(monkeypatch, "pub/tpl", store)

    assert result.exit_code == 0, result.output
    assert "Project template - not installable as addon" in result.output
    assert "gdpm add" not in result.output
    assert "Versions:" not in result.output


def test_info_escapes_markup_in_content(monkeypatch) -> None:
    """店家内容中的方括号按字面显示, 不被 Rich 标记吞掉."""
    store = FakeInfoStore(
        detail=_detail(
            name="[demo] Tools",
            description="Adds [stable] mode.",
        ),
        versions=[{"version": "1.0.0", "stable": "True", "created": "2025-01-01"}],
    )
    result = _invoke(monkeypatch, "pub/brackets", store)

    assert result.exit_code == 0, result.output
    assert "[demo] Tools" in result.output
    assert "[stable]" in result.output


def test_info_without_optional_fields(monkeypatch) -> None:
    """可选字段缺失时不输出对应行."""
    store = FakeInfoStore(
        detail=_detail(
            latest_version="",
            description="Short.",
            author="",
            license="",
            homepage="",
            tags=[],
        ),
        versions=[],
    )
    result = _invoke(monkeypatch, "pub/min", store)

    assert result.exit_code == 0, result.output
    assert "Author:" not in result.output
    assert "License:" not in result.output
    assert "Store:" not in result.output
    assert "Tags:" not in result.output
    assert "gdpm add pub/min" in result.output
