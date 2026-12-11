"""
gdpm init 命令测试.

覆盖已初始化/缺 project.godot/无项目名/过旧 config_version 四类拒绝,
以及 Godot 4 检出与无版本信息两种成功路径; 项目落在 tmp_path (cwd 打桩).
"""

from __future__ import annotations

from click.testing import CliRunner

from gdpm.cli.commands.init import init


def _write_project(tmp_path, content: str) -> None:
    """写入 project.godot."""
    (tmp_path / "project.godot").write_text(content, encoding="utf-8")


def test_init_success_godot4(tmp_path, monkeypatch) -> None:
    """Godot 4 项目: 检出版本约束并生成配置与 addons/."""
    _write_project(
        tmp_path,
        'config_version=5\nconfig/name="My Game"\n'
        'config/features=PackedStringArray("4.7", "Forward Plus")\n',
    )
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(init, [])

    assert result.exit_code == 0, result.output
    assert "Detected Godot 4.7 from project.godot" in result.output
    assert "Initialized My Game" in result.output
    assert "Godot: >=4.7.0" in result.output
    config_text = (tmp_path / "gdproject.toml").read_text(encoding="utf-8")
    assert 'name = "My Game"' in config_text
    assert 'godot = ">=4.7.0"' in config_text
    assert (tmp_path / "addons").is_dir()


def test_init_success_without_detected_version(tmp_path, monkeypatch) -> None:
    """project.godot 无版本信息时回退 >=3.0 且不显示检出行."""
    _write_project(
        tmp_path,
        'config_version=5\nconfig/name="NoVer"\n',
    )
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(init, [])

    assert result.exit_code == 0, result.output
    assert "Detected Godot" not in result.output
    assert "Initialized NoVer" in result.output
    config_text = (tmp_path / "gdproject.toml").read_text(encoding="utf-8")
    assert 'godot = ">=3.0"' in config_text


def test_init_already_initialized(tmp_path, monkeypatch) -> None:
    """已有 gdproject.toml 时拒绝并退出 1."""
    (tmp_path / "gdproject.toml").write_text("[project]\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(init, [])

    assert result.exit_code == 1
    assert "already initialized" in result.output


def test_init_without_project_godot(tmp_path, monkeypatch) -> None:
    """无 project.godot 时给出指引并退出 1."""
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(init, [])

    assert result.exit_code == 1
    assert "No project.godot found" in result.output
    assert "gdpm create" in result.output


def test_init_invalid_project_godot(tmp_path, monkeypatch) -> None:
    """project.godot 缺少项目名时拒绝并退出 1."""
    _write_project(tmp_path, "config_version=5\n")
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(init, [])

    assert result.exit_code == 1
    assert "no project name found" in result.output
    assert 'config/name="..."' in result.output


def test_init_unsupported_config_version(tmp_path, monkeypatch) -> None:
    """过旧的 config_version 时拒绝并退出 1."""
    _write_project(tmp_path, 'config_version=3\nname="Ancient"\n')
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(init, [])

    assert result.exit_code == 1
    assert "Unsupported Godot version" in result.output
    assert "3.x and 4.x only" in result.output
