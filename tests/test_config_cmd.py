"""
gdpm config 命令测试.

覆盖: set 键名校验与整数校验, 空值重置 (删行), ~ 路径展开,
open 的三平台目录打开命令分发.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from gdpm.cli.commands.config.open import config_open
from gdpm.cli.commands.config.set import config_set
from gdpm.config import global_config


def _patch(tmp_path: Path, monkeypatch) -> Path:
    """配置路径隔离到临时目录 (含 open 的直接绑定)."""
    config_path = tmp_path / "config.toml"
    monkeypatch.setattr(global_config, "get_config_path", lambda: config_path)
    monkeypatch.setattr(
        "gdpm.cli.commands.config.open.get_config_path", lambda: config_path
    )
    return config_path


def test_set_writes_only_target_key(tmp_path: Path, monkeypatch) -> None:
    """行级写入: set 一条只出现该键, 不材料化其他默认键."""
    config_path = _patch(tmp_path, monkeypatch)

    result = CliRunner().invoke(
        config_set, ["default_engine", "steam-godot@4.7-stable"]
    )

    assert result.exit_code == 0
    text = config_path.read_text(encoding="utf-8")
    assert 'default_engine = "steam-godot@4.7-stable"' in text
    assert "[defaults]" in text
    # 其他键不得出现 (用户反馈: set 后文件冒出没设过的键)
    for absent in ("godot_path", "parallel_downloads", "[store]", "[cache]", "[ui]"):
        assert absent not in text, absent
    assert "reset to default" not in result.output


def test_set_integer_valid(tmp_path: Path, monkeypatch) -> None:
    config_path = _patch(tmp_path, monkeypatch)

    result = CliRunner().invoke(config_set, ["parallel_downloads", "8"])

    assert result.exit_code == 0
    assert "parallel_downloads = 8" in config_path.read_text(encoding="utf-8")


def test_set_integer_invalid_rejected(tmp_path: Path, monkeypatch) -> None:
    config_path = _patch(tmp_path, monkeypatch)

    result = CliRunner().invoke(config_set, ["parallel_downloads", "abc"])

    assert "positive integer" in result.output
    assert not config_path.exists()


def test_set_zero_rejected(tmp_path: Path, monkeypatch) -> None:
    config_path = _patch(tmp_path, monkeypatch)

    result = CliRunner().invoke(config_set, ["parallel_downloads", "0"])

    assert "positive integer" in result.output
    assert not config_path.exists()


def test_set_unknown_key_lists_options(tmp_path: Path, monkeypatch) -> None:
    _patch(tmp_path, monkeypatch)

    result = CliRunner().invoke(config_set, ["no_such_key", "x"])

    assert "Unknown config key" in result.output
    # 只列已实现的可设置键
    for key in ("default_engine", "parallel_downloads", "cache_dir", "language"):
        assert key in result.output
    # 未实现的键不展示
    for key in ("godot_path", "addons_dir", "store_url"):
        assert key not in result.output


def test_unimplemented_keys_rejected(tmp_path: Path, monkeypatch) -> None:
    """godot_path/addons_dir/store_url 暂无消费方: 不展示也不接受设置."""
    config_path = _patch(tmp_path, monkeypatch)

    for key in ("godot_path", "addons_dir", "store_url"):
        result = CliRunner().invoke(config_set, [key, "x"])
        assert "Unknown config key" in result.output, key
        assert not config_path.exists()


def test_set_empty_value_removes_line(tmp_path: Path, monkeypatch) -> None:
    """空值重置 = 删行: 该文件只有这一个键时, 删行即删文件."""
    config_path = _patch(tmp_path, monkeypatch)
    CliRunner().invoke(config_set, ["default_engine", "x@1.0-stable"])
    assert config_path.exists()

    result = CliRunner().invoke(config_set, ["default_engine", ""])

    assert "reset to default" in result.output
    assert not config_path.exists()


def test_set_preserves_unrelated_lines(tmp_path: Path, monkeypatch) -> None:
    """set 一条只动目标行: 手写行与其他段内容逐字保留."""
    config_path = _patch(tmp_path, monkeypatch)
    config_path.write_text(
        '[store]\nbase_url = "https://mine.example/api"\n\n[ui]\nlanguage = "zh"\n',
        encoding="utf-8",
    )

    result = CliRunner().invoke(config_set, ["parallel_downloads", "8"])

    assert result.exit_code == 0
    text = config_path.read_text(encoding="utf-8")
    assert 'base_url = "https://mine.example/api"' in text
    assert 'language = "zh"' in text
    assert "parallel_downloads = 8" in text


def test_default_engine_empty_line_survives_next_set(
    tmp_path: Path, monkeypatch
) -> None:
    """手写的 default_engine = "" 行在后续 set 重写后仍在 (稀疏模型曾丢弃)."""
    config_path = _patch(tmp_path, monkeypatch)
    config_path.write_text('[defaults]\ndefault_engine = ""\n', encoding="utf-8")

    result = CliRunner().invoke(config_set, ["language", "zh"])

    assert result.exit_code == 0
    text = config_path.read_text(encoding="utf-8")
    assert 'default_engine = ""' in text
    assert 'language = "zh"' in text


def test_open_dispatches_platform_command(tmp_path: Path, monkeypatch) -> None:
    """三平台分别用 open / explorer / xdg-open 打开配置目录."""
    _patch(tmp_path, monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(
        "gdpm.cli.commands.config.open.subprocess.Popen",
        lambda cmd, **kw: calls.append(cmd),
    )

    for system in ("Darwin", "Windows", "Linux"):
        monkeypatch.setattr(
            "gdpm.cli.commands.config.open.platform.system", lambda s=system: s
        )
        CliRunner().invoke(config_open, [])

    assert [cmd[0] for cmd in calls] == ["open", "explorer", "xdg-open"]
    # 打开的是配置文件所在目录 (临时目录的父级 = tmp_path)
    assert all(str(tmp_path) in cmd for cmd in calls)


def test_set_integer_capped_at_max(tmp_path: Path, monkeypatch) -> None:
    """超过上限的配置值按上限落盘 (parallel_downloads 100 -> 32)."""
    config_path = _patch(tmp_path, monkeypatch)

    result = CliRunner().invoke(config_set, ["parallel_downloads", "100"])

    assert result.exit_code == 0
    assert "parallel_downloads = 32" in config_path.read_text(encoding="utf-8")
    assert "= 32" in result.output


def test_set_cache_dir_expands_user(tmp_path: Path, monkeypatch) -> None:
    """~ 输入展开为绝对路径; 展开后等于默认值时按重置删行."""
    config_path = _patch(tmp_path, monkeypatch)

    result = CliRunner().invoke(config_set, ["cache_dir", "~/gdpm-probe"])

    assert result.exit_code == 0
    text = config_path.read_text(encoding="utf-8")
    assert str(Path.home() / "gdpm-probe") in text
    assert "~" not in text

    reset = CliRunner().invoke(config_set, ["cache_dir", "~/.gdpm/cache"])

    assert "reset to default" in reset.output
    assert not config_path.exists()


def test_set_config_value_unknown_key_raises(tmp_path, monkeypatch) -> None:
    """直接 API 调用未知键: 抛 ValueError (CLI 层在上游已拦截)."""
    _patch(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="unknown config key"):
        global_config.set_config_value("bogus_key", "x")


def test_set_config_value_delete_missing_section_is_noop(tmp_path, monkeypatch) -> None:
    """删除键但配置无对应段: 文件原样不动."""
    config_path = _patch(tmp_path, monkeypatch)
    config_path.write_text('[project]\nname = "x"\n', encoding="utf-8")
    before = config_path.read_bytes()

    global_config.set_config_value("default_engine", None)

    assert config_path.read_bytes() == before


def test_set_config_value_delete_keeps_siblings(tmp_path, monkeypatch) -> None:
    """删键只删目标行: 段内其他键与段头保留."""
    config_path = _patch(tmp_path, monkeypatch)
    config_path.write_text(
        '[defaults]\ndefault_engine = "a@1.0"\ngodot_path = "/opt"\n',
        encoding="utf-8",
    )

    global_config.set_config_value("default_engine", None)

    text = config_path.read_text(encoding="utf-8")
    assert "default_engine" not in text
    assert 'godot_path = "/opt"' in text
    assert "[defaults]" in text


def test_set_config_value_replaces_in_place(tmp_path, monkeypatch) -> None:
    """已有键原位替换: 注释与他段保留, 不产生重复键行."""
    config_path = _patch(tmp_path, monkeypatch)
    config_path.write_text(
        '[defaults]\n# keep me\ndefault_engine = "old@1.0"\n\n[store]\nx = 1\n',
        encoding="utf-8",
    )

    global_config.set_config_value("default_engine", "new@2.0")

    text = config_path.read_text(encoding="utf-8")
    assert 'default_engine = "new@2.0"' in text
    assert "old@1.0" not in text
    assert "# keep me" in text
    assert text.count("default_engine =") == 1
    assert "[store]" in text


def test_set_config_value_inserts_missing_key_into_section(
    tmp_path, monkeypatch
) -> None:
    """段存在但键缺失: 追加到段尾空行之前, 不越界到他段."""
    config_path = _patch(tmp_path, monkeypatch)
    config_path.write_text(
        '[defaults]\ngodot_path = "/opt"\n\n[store]\ny = 2\n',
        encoding="utf-8",
    )

    global_config.set_config_value("default_engine", "a@1.0")

    text = config_path.read_text(encoding="utf-8")
    assert 'default_engine = "a@1.0"' in text
    assert text.index("default_engine") < text.index("[store]")
    assert 'godot_path = "/opt"' in text


def test_set_config_value_dedupes_duplicate_keys(tmp_path, monkeypatch) -> None:
    """历史重复键行: 替换时收敛为单行."""
    config_path = _patch(tmp_path, monkeypatch)
    config_path.write_text(
        '[defaults]\ndefault_engine = "dup1@1.0"\ndefault_engine = "dup2@1.0"\n',
        encoding="utf-8",
    )

    global_config.set_config_value("default_engine", "new@2.0")

    text = config_path.read_text(encoding="utf-8")
    assert text.count("default_engine =") == 1
    assert 'default_engine = "new@2.0"' in text


def test_open_oserror_prints_config_path(tmp_path, monkeypatch) -> None:
    """打开目录失败 (OSError): 提示错误并回显配置路径."""
    _patch(tmp_path, monkeypatch)

    def _boom(*args, **kwargs):
        del args, kwargs
        raise OSError("xdg-open missing")

    monkeypatch.setattr("gdpm.cli.commands.config.open.subprocess.Popen", _boom)

    result = CliRunner().invoke(config_open, [])

    assert result.exit_code == 0, result.output
    assert "Failed to open directory" in result.output
    assert "Config path:" in result.output
    # Rich 在 80 列处折行会把长路径截断成多行, 去掉换行后再匹配
    assert str(tmp_path / "config.toml") in result.output.replace("\n", "")


def test_set_unsupported_language_rejected(tmp_path, monkeypatch) -> None:
    """非法 language: 报错列出支持值, 且不写配置 (85-90)."""
    config_path = _patch(tmp_path, monkeypatch)
    config_path.write_text("[defaults]\n", encoding="utf-8")
    before = config_path.read_bytes()

    result = CliRunner().invoke(config_set, ["language", "klingon"])

    assert result.exit_code == 0
    assert "unsupported language" in result.output
    assert "Supported:" in result.output
    assert config_path.read_bytes() == before
