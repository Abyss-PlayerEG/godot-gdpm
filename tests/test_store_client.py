"""
gdpm store 客户端测试.

StoreClient 全方法经 httpx.MockTransport 覆盖 (搜索/详情/版本/下载与
各类失败), parser 覆盖字段映射与类型收敛, resolve_publisher 覆盖
快速路径/精确匹配/无结果/纠错建议/搜索异常.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from gdpm.models.plugin import Plugin
from gdpm.store.client import StoreClient
from gdpm.store.parser import parse_asset_detail, parse_release, parse_search_hit
from gdpm.store.utils import ResolvedPlugin, resolve_publisher

BASE = "https://store.test/api/v1"

DETAIL_JSON: dict[str, Any] = {
    "slug": "alpha",
    "name": "Alpha",
    "description": "A plugin",
    "publisher": {"name": "Alice", "slug": "pub"},
    "license_type": "MIT",
    "tags": [{"display_name": "Addon"}, {"name": "ui"}],
    "reviews_score": 5,
    "store_url": "https://store.test/alpha",
}

RELEASES_JSON: list[dict[str, Any]] = [
    {
        "id": 7,
        "version": "v1.1.0",
        "stable": True,
        "created": "2026-01-01",
        "min_godot_version": "4.2",
        "max_godot_version": None,
        "download_url": "https://cdn.test/alpha.zip",
    },
    {
        "id": 8,
        "version": "v2.0.0",
        "stable": False,
        "created": "2026-02-01",
        "min_godot_version": "4.3",
        "max_godot_version": "4.9",
        "download_url": "https://cdn.test/alpha2.zip",
    },
]


def _run(handler, fn):
    """在 MockTransport 环境中执行客户端协程."""

    async def _wrap():
        client = StoreClient(base_url=BASE)
        original = client._client
        client._client = httpx.AsyncClient(
            base_url=BASE,
            transport=httpx.MockTransport(handler),
            timeout=30.0,
        )
        await original.aclose()
        try:
            return await fn(client)
        finally:
            await client.close()

    return asyncio.run(_wrap())


# ---------- search ----------


def test_search_parses_hits_and_params() -> None:
    """搜索解析嵌套/扁平命中项并携带默认过滤参数."""
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.url.params)
        return httpx.Response(
            200,
            json={
                "hits": [
                    {"asset": DETAIL_JSON},
                    {
                        "slug": "flat",
                        "name": "Flat",
                        "publisher": {"name": "B", "slug": "pubb"},
                        "tags": ["not-a-dict"],
                    },
                ]
            },
        )

    results = _run(handler, lambda c: c.search("alpha", limit=5))

    assert seen["query"] == "alpha"
    assert seen["sort"] == "relevance"
    assert seen["batch_size"] == "5"
    assert seen["type"] == "0"
    assert len(results) == 2
    assert results[0].slug == "alpha"
    assert results[0].author == "Alice"
    assert results[0].publisher_slug == "pub"
    assert results[0].license == "MIT"
    assert results[0].tags == ["Addon", "ui"]
    assert results[0].stars == 5
    assert results[1].slug == "flat"
    assert results[1].tags == []


def test_search_include_projects_drops_type_param() -> None:
    """include_projects=True 时不携带 type 过滤参数."""
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.url.params)
        return httpx.Response(200, json={"hits": []})

    _run(
        handler,
        lambda c: c.search("x", include_projects=True),
    )

    assert seen["query"] == "x"
    assert "type" not in seen


def test_search_http_error_raises() -> None:
    """非 2xx 响应抛出 HTTPStatusError."""

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(500, json={"error": "boom"})

    with pytest.raises(httpx.HTTPStatusError):
        _run(handler, lambda c: c.search("x"))


# ---------- get_plugin / get_versions ----------


def test_get_plugin_fills_latest_from_releases() -> None:
    """有发布列表时用最新发布补全版本与下载信息."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/api/v1/assets/"):
            return httpx.Response(200, json=DETAIL_JSON)
        if path.startswith("/api/v1/releases/"):
            return httpx.Response(200, json=RELEASES_JSON)
        return httpx.Response(404)

    detail = _run(handler, lambda c: c.get_plugin("pub", "alpha"))

    assert detail.slug == "alpha"
    assert detail.latest_version == "v1.1.0"
    assert detail.download_url == "https://cdn.test/alpha.zip"
    assert detail.godot_versions == ["4.2", "4.3"]
    assert detail.repository == ""


def test_get_plugin_without_releases_keeps_empty() -> None:
    """无发布列表时版本字段保持解析默认."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/api/v1/assets/"):
            return httpx.Response(200, json=DETAIL_JSON)
        return httpx.Response(200, json=[])

    detail = _run(handler, lambda c: c.get_plugin("pub", "alpha"))

    assert detail.latest_version == ""
    assert detail.download_url == ""
    assert detail.godot_versions == []


def test_get_versions_parses_and_coerces() -> None:
    """版本列表解析并统一为字符串 (null 转为 'None')."""

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, json=RELEASES_JSON)

    versions = _run(handler, lambda c: c.get_versions("pub", "alpha"))

    assert len(versions) == 2
    first = versions[0]
    assert first["id"] == "7"
    assert first["version"] == "v1.1.0"
    assert first["stable"] == "True"
    assert first["min_godot_version"] == "4.2"
    assert first["max_godot_version"] == "None"
    assert versions[1]["stable"] == "False"


# ---------- download ----------


def _download_handler(content: bytes = b"PK\x03\x04zipdata"):
    """构造 releases + cdn 下载的路由."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/api/v1/releases/"):
            return httpx.Response(200, json=RELEASES_JSON)
        if request.url.host == "cdn.test":
            return httpx.Response(
                200,
                content=content,
                headers={"content-length": str(len(content))},
            )
        return httpx.Response(404)

    return handler


def test_download_exact_version(tmp_path) -> None:
    """按版本精确匹配下载并回报进度."""
    progress: list[tuple[int, int, float]] = []

    def _cb(current: int, total: int, speed: float) -> None:
        progress.append((current, total, speed))

    zip_path = _run(
        _download_handler(),
        lambda c: c.download(
            "pub", "alpha", "v2.0.0", tmp_path / "dl", on_progress=_cb
        ),
    )

    assert zip_path.name == "alpha-v2.0.0.zip"
    assert zip_path.read_bytes() == b"PK\x03\x04zipdata"
    assert progress
    assert progress[-1][0] == progress[-1][1] == len(b"PK\x03\x04zipdata")


def test_download_falls_back_to_latest(tmp_path) -> None:
    """目标版本缺失时回退到最新发布 (文件名仍用请求版本)."""
    zip_path = _run(
        _download_handler(),
        lambda c: c.download("pub", "alpha", "v9.9.9", tmp_path / "dl"),
    )

    assert zip_path.name == "alpha-v9.9.9.zip"
    assert zip_path.read_bytes() == b"PK\x03\x04zipdata"


def test_download_without_releases_raises(tmp_path) -> None:
    """无任何发布时抛 ValueError."""

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, json=[])

    with pytest.raises(ValueError, match="No releases found"):
        _run(handler, lambda c: c.download("pub", "alpha", "v1.0.0", tmp_path))


def test_download_without_url_raises(tmp_path) -> None:
    """发布缺少下载地址时抛 ValueError."""

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(
            200, json=[{"id": 1, "version": "v1.0.0", "download_url": ""}]
        )

    with pytest.raises(ValueError, match="No download URL"):
        _run(handler, lambda c: c.download("pub", "alpha", "v1.0.0", tmp_path))


def test_download_http_error_raises(tmp_path) -> None:
    """下载端点非 2xx 抛 HTTPStatusError."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/api/v1/releases/"):
            return httpx.Response(200, json=RELEASES_JSON)
        return httpx.Response(404)

    with pytest.raises(httpx.HTTPStatusError):
        _run(handler, lambda c: c.download("pub", "alpha", "v1.0.0", tmp_path))


# ---------- parser ----------


def test_parse_search_hit_prefers_display_name() -> None:
    """命中项标签优先 display_name, 回退 name, 丢弃非字典与空值."""
    plugin = parse_search_hit(
        {
            "slug": "s",
            "name": "N",
            "tags": [
                {"display_name": "显示名"},
                {"name": "fallback"},
                "raw-string",
                {"display_name": ""},
            ],
            "publisher": {},
        }
    )

    assert plugin.tags == ["显示名", "fallback"]
    assert plugin.author == ""
    assert plugin.publisher_slug == ""


def test_parse_asset_detail_maps_fields() -> None:
    """详情解析映射各字段到 PluginDetail."""
    detail = parse_asset_detail(DETAIL_JSON)

    assert detail.slug == "alpha"
    assert detail.name == "Alpha"
    assert detail.description == "A plugin"
    assert detail.author == "Alice"
    assert detail.publisher_slug == "pub"
    assert detail.license == "MIT"
    assert detail.tags == ["Addon", "ui"]
    assert detail.stars == 5
    assert detail.homepage == "https://store.test/alpha"
    assert detail.latest_version == ""


def test_parse_release_coercion() -> None:
    """发布记录: id 转字符串, stable 转 'True'/'False', null 转 'None'."""
    parsed = parse_release(
        {
            "id": 3,
            "version": "v1.0.0",
            "stable": False,
            "min_godot_version": None,
        }
    )

    assert parsed["id"] == "3"
    assert parsed["stable"] == "False"
    assert parsed["min_godot_version"] == "None"
    assert parsed["max_godot_version"] == ""


# ---------- resolve_publisher ----------


# pylint: disable-next=too-few-public-methods
class _FakeStore:
    """resolve_publisher 用的搜索桩."""

    def __init__(
        self,
        results: list[Plugin] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.results = results or []
        self.error = error

    async def search(self, query: str, *, limit: int = 20) -> list[Plugin]:
        del query, limit
        if self.error:
            raise self.error
        return self.results


def _plugin(slug: str, publisher: str) -> Plugin:
    """构造搜索结果样例."""
    return Plugin(
        slug=slug,
        name=slug,
        description="",
        author="",
        publisher_slug=publisher,
        license="",
    )


def test_resolve_publisher_slash_input() -> None:
    """含斜杠时直接拆分, 不查商店."""
    store = _FakeStore(error=AssertionError("should not search"))

    resolved = asyncio.run(resolve_publisher(store, "pub/slug"))

    assert resolved == ResolvedPlugin(publisher="pub", slug="slug")


def test_resolve_publisher_exact_match() -> None:
    """搜索命中精确 slug 时返回其发布者."""
    store = _FakeStore(results=[_plugin("other", "p1"), _plugin("alpha", "p2")])

    resolved = asyncio.run(resolve_publisher(store, "alpha"))

    assert resolved.found is True
    assert resolved.publisher == "p2"
    assert resolved.slug == "alpha"


def test_resolve_publisher_no_results() -> None:
    """搜索无结果时给出未找到错误."""
    store = _FakeStore(results=[])

    resolved = asyncio.run(resolve_publisher(store, "ghost"))

    assert resolved.found is False
    assert resolved.error == "Plugin 'ghost' not found in Godot Store"


def test_resolve_publisher_suggestion() -> None:
    """无精确匹配时给出纠错建议."""
    store = _FakeStore(results=[_plugin("limbo-ai", "rsubtil")])

    resolved = asyncio.run(resolve_publisher(store, "limbo"))

    assert resolved.found is False
    assert "Did you mean: limbo-ai?" in resolved.error


def test_resolve_publisher_search_error() -> None:
    """搜索异常转为解析失败结果."""
    store = _FakeStore(error=RuntimeError("network down"))

    resolved = asyncio.run(resolve_publisher(store, "alpha"))

    assert resolved.found is False
    assert "Failed to search for 'alpha': network down" in resolved.error
