"""
gdpm cache.file_cache 协议方法测试.

get/put/has/size 与键→路径映射 (斜杠替换、分片字母、空发布者回退).
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from gdpm.cache.file_cache import FileCache

if TYPE_CHECKING:
    from pathlib import Path


def test_put_get_has_roundtrip(tmp_path: Path) -> None:
    """put 复制文件进分片目录, get/has 按键回查, 缺失键返回 None/False."""
    cache = FileCache(tmp_path / "cache")
    src = tmp_path / "src.zip"
    src.write_bytes(b"zipdata")

    dest = cache.put("pub/myplug@1.0.0", src)

    assert dest.parent == cache.path / "p"
    assert dest.read_bytes() == b"zipdata"
    assert cache.size() == len(b"zipdata")
    assert cache.has("pub/myplug@1.0.0") is True
    assert cache.get("pub/myplug@1.0.0") == dest
    assert cache.get("pub/missing@9.9.9") is None
    assert cache.has("pub/missing@9.9.9") is False


def test_size_zero_when_dir_missing(tmp_path: Path) -> None:
    """缓存目录被外部移除时 size 归零."""
    cache_dir = tmp_path / "cache"
    cache = FileCache(cache_dir)
    shutil.rmtree(cache_dir)

    assert cache.size() == 0


def test_key_path_edges(tmp_path: Path) -> None:
    """无斜杠键取整串首字母, 空发布者回退 x, 斜杠与反斜杠均被替换."""
    cache = FileCache(tmp_path / "cache")

    assert cache._key_path("solo-key") == cache.path / "s" / "solo-key"
    assert cache._letter_dir("") == cache.path / "x"
    escaped = cache._key_path("a/b\\c")
    assert escaped.name == "a_b_c"
    assert escaped.parent == cache.path / "a"
