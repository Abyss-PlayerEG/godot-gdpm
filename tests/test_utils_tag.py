"""
gdpm utils.tag 测试.

覆盖 read_plugin_tag 的缺失/空标记回退, 与 scan_addons 对散落文件的跳过.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from gdpm.utils.tag import read_plugin_tag, scan_addons

if TYPE_CHECKING:
    from pathlib import Path


def test_read_plugin_tag_missing_file_returns_none(tmp_path: Path) -> None:
    """目录无 tag.gdpm → None."""
    addon = tmp_path / "plain"
    addon.mkdir()

    assert read_plugin_tag(addon) is None


def test_read_plugin_tag_empty_content_returns_none(tmp_path: Path) -> None:
    """tag.gdpm 存在但内容为空/纯空白 → None."""
    addon = tmp_path / "empty"
    addon.mkdir()
    (addon / "tag.gdpm").write_text("   \n", encoding="utf-8")

    assert read_plugin_tag(addon) is None


def test_scan_addons_skips_plain_files(tmp_path: Path) -> None:
    """addons 下的散落文件被跳过, 只返回带标记的目录."""
    (tmp_path / "README.md").write_text("x", encoding="utf-8")
    tagged = tmp_path / "plug"
    tagged.mkdir()
    (tagged / "tag.gdpm").write_text("store+pub/plug", encoding="utf-8")
    untagged = tmp_path / "untagged"
    untagged.mkdir()

    results = scan_addons(tmp_path)

    assert [p.name for p, _ in results] == ["plug"]
    assert results[0][1].slug == "plug"
    assert results[0][1].source == "store+pub/plug"
