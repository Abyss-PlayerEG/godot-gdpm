"""
缓存索引 (cache.index) 测试.

覆盖分片索引损坏与非 dict JSON 的空索引兜底、_save_letter 对未加载
分片的早返回、has 查询两态、remove 未命中返回 False; 索引文件全部写
在 tmp_path 下, 不碰真实缓存目录.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from gdpm.cache.index import CacheIndex

if TYPE_CHECKING:
    from pathlib import Path


def _write_index_text(tmp_path: Path, letter: str, text: str) -> Path:
    """向分片目录写入 index.json 原始文本, 返回文件路径."""
    path = tmp_path / "downloads" / letter / "index.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_index(tmp_path: Path, letter: str, entries: dict) -> Path:
    """向分片目录写入合法索引条目."""
    return _write_index_text(tmp_path, letter, json.dumps(entries))


def _write_single_entry_index(tmp_path: Path) -> Path:
    """写入只含一条记录的 p 分片索引."""
    entries = {"pub/plug@1.0.0": {"file": "f.zip", "downloaded_at": "2024-01-01"}}
    return _write_index(tmp_path, "p", entries)


def test_corrupt_index_json_treated_as_empty(tmp_path: Path) -> None:
    """索引文件 JSON 损坏时按空索引处理."""
    _write_index_text(tmp_path, "p", "{broken json")
    index = CacheIndex(tmp_path / "downloads")

    assert index._load_letter("p") == {}
    assert index.get("pub/plug@1.0.0") is None


def test_non_dict_index_json_treated_as_empty(tmp_path: Path) -> None:
    """索引文件根不是 dict JSON (如数组) 时同样按空索引处理."""
    _write_index_text(tmp_path, "p", "[1, 2, 3]")
    index = CacheIndex(tmp_path / "downloads")

    assert index._load_letter("p") == {}
    assert index.get("pub/plug@1.0.0") is None


def test_save_letter_skips_unloaded_letter(tmp_path: Path) -> None:
    """_save_letter 对未加载过的分片早返回, 不建目录也不写文件."""
    index = CacheIndex(tmp_path / "downloads")

    index._save_letter("z")

    assert not (tmp_path / "downloads" / "z").exists()


def test_has_true_for_existing_key(tmp_path: Path) -> None:
    """索引中已有的键 has 返回 True."""
    _write_single_entry_index(tmp_path)
    index = CacheIndex(tmp_path / "downloads")

    assert index.has("pub/plug@1.0.0") is True


def test_has_false_for_missing_key(tmp_path: Path) -> None:
    """索引中没有的键 has 返回 False, 分片已加载也不例外."""
    _write_single_entry_index(tmp_path)
    index = CacheIndex(tmp_path / "downloads")

    assert index.has("pub/ghost@9.9.9") is False


def test_remove_missing_key_returns_false(tmp_path: Path) -> None:
    """remove 删除索引中不存在的键返回 False, 已有记录不受影响."""
    _write_single_entry_index(tmp_path)
    index = CacheIndex(tmp_path / "downloads")

    assert index.remove("pub/ghost@9.9.9") is False
    assert index.has("pub/plug@1.0.0") is True
