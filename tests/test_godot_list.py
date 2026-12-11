"""
gdpm godot list 命令测试.

覆盖排序/通道/筛选/分页四个纯函数, 本地列表 (托管目录/本地注册/
空态/筛选空态/预发布隐藏/-id 列) 与远程列表 (分页/-a/旧版隐藏/
过滤/空态/拉取失败); 引擎目录与网络经打桩隔离.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from click.testing import CliRunner

from gdpm.cli.commands.godot.common import RemoteRelease
from gdpm.cli.commands.godot.list import (
    _filter_local_rows,
    _local_channel,
    _paginate_remote,
    _sort_local_rows,
    _version_nums,
    godot_list,
)

if TYPE_CHECKING:
    from pathlib import Path


def _release(
    tag: str, *, stable: bool = True, date: str = "2026-01-01"
) -> RemoteRelease:
    """构造远程版本条目."""
    channel = "stable" if stable else tag.partition("-")[2].rstrip("0123456789")
    return RemoteRelease(tag=tag, date=date, stable=stable, channel=channel)


# ---------- 纯函数 ----------


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("4.10-stable", (4, 10)),
        ("4.7", (4, 7)),
        ("not-a-version", ()),
        ("4.x", ()),
    ],
)
def test_version_nums(version: str, expected: tuple[int, ...]) -> None:
    """版本号数字段提取与非法输入回退."""
    assert _version_nums(version) == expected


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("4.4-stable-csharp", "stable"),
        ("4.8-rc1", "rc"),
        ("4.7-stable", "stable"),
        ("4.7", ""),
        ("weird", ""),
    ],
)
def test_local_channel(version: str, expected: str) -> None:
    """本地版本串的通道推导 (含 flavor 后缀剥离)."""
    assert _local_channel(version) == expected


def test_sort_local_rows_order() -> None:
    """数值降序为主, 同版本 stable 先于 rc, 无法解析排最后."""
    rows = [
        {"name": "gdpm", "version": "3.6.2-stable", "source": ""},
        {"name": "gdpm", "version": "-", "source": ""},
        {"name": "gdpm", "version": "4.8-rc1", "source": ""},
        {"name": "gdpm", "version": "4.10-stable", "source": ""},
        {"name": "gdpm", "version": "4.7-stable", "source": ""},
        {"name": "gdpm", "version": "4.8-stable", "source": ""},
    ]

    _sort_local_rows(rows)

    assert [r["version"] for r in rows] == [
        "4.10-stable",
        "4.8-stable",
        "4.8-rc1",
        "4.7-stable",
        "3.6.2-stable",
        "-",
    ]


def test_sort_local_rows_name_tiebreak() -> None:
    """同版本同通道时按名称升序保证确定性."""
    rows = [
        {"name": "beta-engine", "version": "4.7-stable", "source": ""},
        {"name": "alpha-engine", "version": "4.7-stable", "source": ""},
    ]

    _sort_local_rows(rows)

    assert [r["name"] for r in rows] == ["alpha-engine", "beta-engine"]


def test_filter_local_rows_stable_only_and_prefix() -> None:
    """非 stable 通道被排除, 未知通道保留, 前缀过滤生效."""
    rows = [
        {"version": "4.7-stable"},
        {"version": "4.8-rc1"},
        {"version": "-"},
        {"version": "3.6.2-stable"},
    ]

    assert [r["version"] for r in _filter_local_rows(rows, "")] == [
        "4.7-stable",
        "-",
        "3.6.2-stable",
    ]
    assert [r["version"] for r in _filter_local_rows(rows, "4.")] == ["4.7-stable"]


def test_paginate_remote_stable_and_paging() -> None:
    """默认视图只含 stable 正式版并按页切片."""
    releases = [_release(f"4.{i}-stable") for i in range(35)]
    releases.append(_release("4.9-rc1", stable=False))

    page_rows, total_pages, page = _paginate_remote(releases, "", False, 1)

    assert len(page_rows) == 30
    assert total_pages == 2
    assert page == 1

    page_rows, total_pages, page = _paginate_remote(releases, "", False, 2)

    assert len(page_rows) == 5
    assert (total_pages, page) == (2, 2)


def test_paginate_remote_page_clamped() -> None:
    """越界页码收敛到有效范围."""
    releases = [_release(f"4.{i}-stable") for i in range(3)]

    _, total_pages, page = _paginate_remote(releases, "", False, 99)

    assert total_pages == 1
    assert page == 1


def test_paginate_remote_show_all_skips_paging() -> None:
    """-a 不分页且不受旧版本隐藏限制."""
    releases = [_release("2.4.6")] + [_release(f"4.{i}-stable") for i in range(35)]

    page_rows, total_pages, page = _paginate_remote(releases, "", True, 1)

    assert len(page_rows) == 36
    assert (total_pages, page) == (1, 1)


def test_paginate_remote_filter_exempt_from_old_hiding() -> None:
    """-V 显式筛选不受旧版本 (1.x/2.x) 隐藏限制."""
    releases = [_release("2.4.6"), _release("4.7-stable")]

    page_rows, _, _ = _paginate_remote(releases, "2.", False, 1)

    assert [r.tag for r in page_rows] == ["2.4.6"]

    page_rows, _, _ = _paginate_remote(releases, "", False, 1)

    assert [r.tag for r in page_rows] == ["4.7-stable"]


# ---------- 本地列表 ----------


def _patch_local(monkeypatch, tmp_path: Path, engines: dict | None = None) -> Path:
    """打桩托管引擎目录与本地注册配置."""
    engines_dir = tmp_path / "engines"
    engines_dir.mkdir(exist_ok=True)
    config_path = tmp_path / "local-engines.json"
    config_path.write_text(json.dumps({"engines": engines or {}}), encoding="utf-8")
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.list.get_engines_dir", lambda: engines_dir
    )
    monkeypatch.setattr(
        "gdpm.config.local_engines.get_config_path", lambda: config_path
    )
    return engines_dir


def test_list_local_table(monkeypatch, tmp_path) -> None:
    """本地列表同时展示托管目录与注册引擎."""
    engines_dir = _patch_local(
        monkeypatch,
        tmp_path,
        engines={"steam": {"path": "/opt/godot", "version": "4.7-stable"}},
    )
    (engines_dir / "4.7.2-stable").mkdir()

    result = CliRunner().invoke(godot_list, [])

    assert result.exit_code == 0, result.output
    assert "Installed Godot (2)" in result.output
    assert "gdpm-godot" in result.output
    assert "4.7.2-stable" in result.output
    assert "steam" in result.output
    assert "4.7-stable" in result.output


def test_list_local_id_column(monkeypatch, tmp_path) -> None:
    """-id 展示 Name@Version 单列."""
    _patch_local(
        monkeypatch,
        tmp_path,
        engines={"steam": {"path": "/opt/godot", "version": "4.7-stable"}},
    )

    result = CliRunner().invoke(godot_list, ["-id"])

    assert "steam@4.7-stable" in result.output


def test_list_local_empty(monkeypatch, tmp_path) -> None:
    """无任何引擎时给出安装指引."""
    _patch_local(monkeypatch, tmp_path)

    result = CliRunner().invoke(godot_list, [])

    assert "No Godot versions installed." in result.output
    assert "gdpm godot install <version>" in result.output


def test_list_local_empty_with_filter(monkeypatch, tmp_path) -> None:
    """筛选无命中时给出筛选提示."""
    _patch_local(
        monkeypatch,
        tmp_path,
        engines={"steam": {"path": "/opt/g", "version": "4.7-stable"}},
    )

    result = CliRunner().invoke(godot_list, ["-V", "9.9"])

    assert "No engines match the filter." in result.output
    assert "gdpm godot list" in result.output


def test_list_local_hides_prerelease(monkeypatch, tmp_path) -> None:
    """预发布通道的本地引擎不展示."""
    _patch_local(
        monkeypatch,
        tmp_path,
        engines={
            "rc-engine": {"path": "/opt/rc", "version": "4.8-rc1"},
            "stable-engine": {"path": "/opt/s", "version": "4.7-stable"},
        },
    )

    result = CliRunner().invoke(godot_list, [])

    assert "stable-engine" in result.output
    assert "rc-engine" not in result.output
    assert "Installed Godot (1)" in result.output


# ---------- 远程列表 ----------


def _patch_remote(monkeypatch, releases, error: Exception | None = None) -> None:
    """打桩远程版本拉取."""

    def _fetch():
        if error:
            raise error
        return releases

    monkeypatch.setattr("gdpm.cli.commands.godot.list.fetch_remote_versions", _fetch)


def test_list_remote_paginated(monkeypatch, tmp_path) -> None:
    """远程默认视图分页展示并标注页码."""
    _patch_remote(monkeypatch, [_release(f"4.{i}-stable") for i in range(35)])

    result = CliRunner().invoke(godot_list, ["--remote"])

    assert result.exit_code == 0, result.output
    assert "(page 1/2)" in result.output
    assert "4.0-stable" in result.output
    assert "4.34-stable" not in result.output

    result = CliRunner().invoke(godot_list, ["--remote", "-p", "2"])

    assert "(page 2/2)" in result.output
    assert "4.34-stable" in result.output


def test_list_remote_show_all(monkeypatch, tmp_path) -> None:
    """-a 一次展示全部并标注总条数."""
    _patch_remote(monkeypatch, [_release(f"4.{i}-stable") for i in range(35)])

    result = CliRunner().invoke(godot_list, ["--remote", "-a"])

    assert "(35)" in result.output
    assert "page" not in result.output


def test_list_remote_hides_old_versions(monkeypatch, tmp_path) -> None:
    """默认视图隐藏 1.x/2.x 旧版本, -V 显式筛选可见."""
    _patch_remote(monkeypatch, [_release("2.4.6"), _release("4.7-stable")])

    result = CliRunner().invoke(godot_list, ["--remote"])
    assert "2.4.6" not in result.output
    assert "4.7-stable" in result.output

    result = CliRunner().invoke(godot_list, ["--remote", "-V", "2."])
    assert "2.4.6" in result.output


def test_list_remote_excludes_prerelease(monkeypatch, tmp_path) -> None:
    """远程列表排除非 stable 通道."""
    _patch_remote(
        monkeypatch,
        [_release("4.8-rc1", stable=False), _release("4.7-stable")],
    )

    result = CliRunner().invoke(godot_list, ["--remote", "-a"])

    assert "4.7-stable" in result.output
    assert "4.8-rc1" not in result.output


def test_list_remote_empty(monkeypatch, tmp_path) -> None:
    """无可用版本时提示使用 -a."""
    _patch_remote(monkeypatch, [])

    result = CliRunner().invoke(godot_list, ["--remote"])

    assert "No versions found." in result.output
    assert "-a" in result.output


def test_list_remote_fetch_error(monkeypatch, tmp_path) -> None:
    """拉取失败时输出错误而非崩溃."""
    _patch_remote(monkeypatch, [], error=RuntimeError("mirror down"))

    result = CliRunner().invoke(godot_list, ["--remote"])

    assert result.exit_code == 0, result.output
    assert "Failed to fetch versions: mirror down" in result.output
