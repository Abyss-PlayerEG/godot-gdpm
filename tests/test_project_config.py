"""
gdpm config.project 测试.

覆盖 read_project_config 缺文件报错, 与 write_project_config 对低频字段
(description / path 依赖 / dev 本地与 path / scripts) 的写入与读回保真.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from gdpm.config.project import (
    ProjectConfig,
    read_project_config,
    write_project_config,
)
from gdpm.models.dependency import Dependency

if TYPE_CHECKING:
    from pathlib import Path


def test_read_missing_config_raises(tmp_path: Path) -> None:
    """配置文件不存在: 抛 FileNotFoundError 指明路径 (119)."""
    with pytest.raises(FileNotFoundError, match="Config not found"):
        read_project_config(tmp_path / "gdproject.toml")


def test_write_reads_back_low_frequency_fields(tmp_path: Path) -> None:
    """低频字段写入并读回: description/path/dev 本地与 path/scripts."""
    config = ProjectConfig(
        name="proj",
        description="A tool",
        dependencies={
            "withpath": Dependency.from_spec("withpath", "^1.0.0", path="/opt/p"),
        },
        dev_dependencies={
            "devlocal": Dependency.from_spec("devlocal", "*", is_local=True),
            "devpath": Dependency.from_spec("devpath", "~2.0.0", path="/opt/d"),
        },
        scripts={"test": "pytest -q"},
    )
    path = tmp_path / "gdproject.toml"

    write_project_config(config, path)
    text = path.read_text(encoding="utf-8")
    # 写出面: 各低频分支都要落盘
    assert 'description = "A tool"' in text
    assert 'path = "/opt/p"' in text
    assert "[dev-dependencies]" in text
    assert "devlocal = { local = true }" in text
    assert 'path = "/opt/d"' in text
    assert "[scripts]" in text
    assert 'test = "pytest -q"' in text

    # 读回面: round-trip 保真
    loaded = read_project_config(path)
    assert loaded.description == "A tool"
    assert loaded.dependencies["withpath"].path == "/opt/p"
    assert loaded.dev_dependencies["devlocal"].is_local is True
    assert loaded.dev_dependencies["devpath"].path == "/opt/d"
    assert loaded.scripts == {"test": "pytest -q"}
