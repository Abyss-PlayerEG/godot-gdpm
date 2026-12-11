"""
gdpm import 的缓存根测试.

Store 导入必须走全局 cache_dir 配置 (与 sync/add 同一个缓存);
此前硬编码项目内 .gdpm/cache, cache info/clean 看不见导入的下载.
"""

from __future__ import annotations

from pathlib import Path

from gdpm.cli.commands.import_cmd import _store_import_cache
from gdpm.config.global_config import GlobalConfig


def test_store_import_cache_follows_config(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        "gdpm.cli.commands.import_cmd.read_global_config",
        lambda: GlobalConfig(cache_dir=str(tmp_path / "probe-cache")),
    )
    assert _store_import_cache().path == tmp_path / "probe-cache" / "downloads"


def test_store_import_cache_default(monkeypatch, tmp_path) -> None:
    """未配置时回退默认目录 (家目录打桩到 tmp, 不碰真实 $HOME)."""
    monkeypatch.setattr(
        "gdpm.cli.commands.import_cmd.read_global_config",
        GlobalConfig,
    )
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert _store_import_cache().path == tmp_path / ".gdpm" / "cache" / "downloads"
