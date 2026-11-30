"""
gdpm cache 命令测试.

覆盖 info 的体积分档 (B/KB/MB) 与插件计数, clean 的空缓存/确认/拒绝/
跳过确认路径; 全局配置打桩到 tmp_path, 不触碰真实 $HOME.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from click.testing import CliRunner

from gdpm.cli.commands.cache import cache

if TYPE_CHECKING:
    from pathlib import Path


def _patch_config(monkeypatch, tmp_path: Path) -> Path:
    """打桩全局配置, 返回缓存目录."""
    cache_dir = tmp_path / "cache"
    monkeypatch.setattr(
        "gdpm.cli.commands.cache.read_global_config",
        lambda: SimpleNamespace(cache_dir=str(cache_dir)),
    )
    return cache_dir


def _make_file(cache_dir: Path, letter: str, name: str, size: int) -> Path:
    """在 downloads/<letter>/ 下创建指定大小的缓存文件."""
    letter_dir = cache_dir / "downloads" / letter
    letter_dir.mkdir(parents=True, exist_ok=True)
    target = letter_dir / name
    target.write_bytes(b"x" * size)
    return target


@pytest.mark.parametrize(
    ("size", "expected"),
    [(100, "100 B"), (1500, "1.5 KB"), (3 * 1024 * 1024, "3.0 MB")],
)
def test_cache_info_size_tiers(
    monkeypatch, tmp_path: Path, size: int, expected: str
) -> None:
    """info 按 B/KB/MB 三档格式化体积并统计插件数."""
    cache_dir = _patch_config(monkeypatch, tmp_path)
    _make_file(cache_dir, "a", "plug@1.0.zip", size)

    result = CliRunner().invoke(cache, ["info"])

    assert result.exit_code == 0, result.output
    assert expected in result.output
    assert "Cache dir:" in result.output
    assert "Plugins:    1" in result.output


def test_cache_info_counts_zips_only(monkeypatch, tmp_path: Path) -> None:
    """插件数只统计 zip, 体积统计全部文件."""
    cache_dir = _patch_config(monkeypatch, tmp_path)
    _make_file(cache_dir, "a", "x.zip", 10)
    _make_file(cache_dir, "a", "README.txt", 10)
    _make_file(cache_dir, "b", "y.zip", 10)
    _make_file(cache_dir, "b", "z.zip", 10)

    result = CliRunner().invoke(cache, ["info"])

    assert "40 B" in result.output
    assert "Plugins:    3" in result.output


def test_cache_info_empty(monkeypatch, tmp_path: Path) -> None:
    """空缓存显示 0 B 与 0 插件."""
    _patch_config(monkeypatch, tmp_path)

    result = CliRunner().invoke(cache, ["info"])

    assert result.exit_code == 0, result.output
    assert "0 B" in result.output
    assert "Plugins:    0" in result.output


def test_cache_clean_already_empty(monkeypatch, tmp_path: Path) -> None:
    """空缓存直接提示, 不进入确认."""
    _patch_config(monkeypatch, tmp_path)

    result = CliRunner().invoke(cache, ["clean"])

    assert result.exit_code == 0, result.output
    assert "Cache is already empty." in result.output


def test_cache_clean_with_yes_flag(monkeypatch, tmp_path: Path) -> None:
    """-y 跳过确认直接清理."""
    cache_dir = _patch_config(monkeypatch, tmp_path)
    _make_file(cache_dir, "a", "pub_plug@1.0", 100)

    result = CliRunner().invoke(cache, ["clean", "-y"])

    assert result.exit_code == 0, result.output
    assert "Cache cleaned (100 B freed)" in result.output
    assert not (cache_dir / "downloads" / "a").exists()


def test_cache_clean_declined(monkeypatch, tmp_path: Path) -> None:
    """确认时选 n 则中止且保留缓存."""
    cache_dir = _patch_config(monkeypatch, tmp_path)
    target = _make_file(cache_dir, "a", "plug@1.0.zip", 1500)

    result = CliRunner().invoke(cache, ["clean"], input="n\n")

    assert result.exit_code == 0, result.output
    assert "This will remove 1.5 KB of cached files." in result.output
    assert "Cancelled." in result.output
    assert target.exists()


def test_cache_clean_confirmed(monkeypatch, tmp_path: Path) -> None:
    """确认时选 y 则清理并报告释放体积."""
    cache_dir = _patch_config(monkeypatch, tmp_path)
    _make_file(cache_dir, "a", "plug@1.0.zip", 1500)

    result = CliRunner().invoke(cache, ["clean"], input="y\n")

    assert result.exit_code == 0, result.output
    assert "Cache cleaned (1.5 KB freed)" in result.output
    assert list((cache_dir / "downloads").iterdir()) == []
