"""
gdpm create 命令测试.

覆盖默认创建 (-y)、交互问答 (名称/版本/引擎确认与多引擎选择/取消)、
项目已存在、Godot 3 两种版本格式、引擎自动与手动设置、
以及 --open 的钉子/默认引擎/无引擎/非零退出/启动失败路径.
questionary 与 subprocess.Popen 经假实现隔离, 项目落在 tmp_path.
"""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING

from click.testing import CliRunner

from gdpm.cli.commands.create import create

if TYPE_CHECKING:
    from pathlib import Path


def _q(
    monkeypatch,
    *,
    text=None,
    select=None,
    confirm=None,
) -> None:
    """打桩 questionary: 每类问答共享答案队列, 按序返回, 用尽后重复末位."""

    def _make(value):
        seq = list(value) if isinstance(value, list) else [value]
        state = {"i": 0}

        def _ask(*args, **kwargs):
            del args, kwargs
            i = min(state["i"], len(seq) - 1)
            state["i"] += 1
            return seq[i]

        return _ask

    text_ask = _make(text)
    select_ask = _make(select)
    confirm_ask = _make(confirm)
    fake = SimpleNamespace(
        text=lambda *a, **k: SimpleNamespace(ask=text_ask),
        select=lambda *a, **k: SimpleNamespace(ask=select_ask),
        confirm=lambda *a, **k: SimpleNamespace(ask=confirm_ask),
    )
    monkeypatch.setattr("gdpm.cli.commands.create.questionary", fake)


def _engines(
    monkeypatch,
    tmp_path: Path,
    *,
    dirs: tuple[str, ...] = (),
    local: dict | None = None,
) -> None:
    """打桩托管引擎目录与本地注册表."""
    engines_dir = tmp_path / "engines"
    engines_dir.mkdir(exist_ok=True)
    for d in dirs:
        (engines_dir / d).mkdir()
    config_path = tmp_path / "local-engines.json"
    config_path.write_text(json.dumps({"engines": local or {}}), encoding="utf-8")
    monkeypatch.setattr("gdpm.cli.commands.create.get_engines_dir", lambda: engines_dir)
    monkeypatch.setattr(
        "gdpm.config.local_engines.get_config_path", lambda: config_path
    )


def _patch_resolve(monkeypatch, binary: str | None = "/usr/bin/godot") -> None:
    """打桩引擎路径解析."""
    monkeypatch.setattr(
        "gdpm.cli.commands.create.resolve_engine_path",
        lambda name, version: binary,
    )


def _patch_popen(
    monkeypatch,
    *,
    ret: int | None = 0,
    timeout: bool = False,
    error: Exception | None = None,
) -> list[list[str]]:
    """打桩 Popen, 返回被调用的命令列表."""
    calls: list[list[str]] = []
    raise_timeout = timeout

    # pylint: disable-next=too-few-public-methods
    class _Proc:
        def wait(self, timeout: float | None = None) -> int | None:
            del timeout
            if raise_timeout:
                raise subprocess.TimeoutExpired(cmd="godot", timeout=1)
            return ret

    def _popen(args, **kwargs):
        del kwargs
        if error:
            raise error
        calls.append(list(args))
        return _Proc()

    monkeypatch.setattr("gdpm.cli.commands.create.subprocess.Popen", _popen)
    return calls


def _run(
    monkeypatch,
    tmp_path: Path,
    args: tuple[str, ...] = (),
    **answers,
) -> object:
    """切到临时目录、打桩问答后执行 create."""
    monkeypatch.chdir(tmp_path)
    _q(monkeypatch, **answers)
    return CliRunner().invoke(create, list(args))


# ---------- 创建流程 ----------


def test_create_yes_uses_defaults(monkeypatch, tmp_path) -> None:
    """-y 无参数: 默认名称与默认版本, 生成 Godot 4 项目文件."""
    _engines(monkeypatch, tmp_path)
    result = _run(monkeypatch, tmp_path, ("--yes",))

    assert result.exit_code == 0, result.output
    assert "created successfully" in result.output
    project = tmp_path / "gdpm-project"
    assert (project / "gdproject.toml").exists()
    assert (project / "addons").is_dir()
    godot_text = (project / "project.godot").read_text(encoding="utf-8")
    assert "config_version=5" in godot_text
    assert 'config/name="gdpm-project"' in godot_text
    assert 'PackedStringArray("4.7", "Forward Plus")' in godot_text
    config_text = (project / "gdproject.toml").read_text(encoding="utf-8")
    assert 'godot = ">=4.7.0"' in config_text
    assert not (project / ".engines-conf.json").exists()


def test_create_prompt_name_and_version(monkeypatch, tmp_path) -> None:
    """无名称参数时依次询问名称与版本."""
    _engines(monkeypatch, tmp_path)
    result = _run(monkeypatch, tmp_path, text=["mygame", "4.6-stable"])

    assert result.exit_code == 0, result.output
    project = tmp_path / "mygame"
    assert (project / "project.godot").exists()
    godot_text = (project / "project.godot").read_text(encoding="utf-8")
    assert 'PackedStringArray("4.6", "Forward Plus")' in godot_text


def test_create_existing_project_skipped(monkeypatch, tmp_path) -> None:
    """名称等于目录名时在原地检查, 已存在则跳过."""
    (tmp_path / "gdproject.toml").write_text(
        "[project]\nname = 'x'\n", encoding="utf-8"
    )
    _engines(monkeypatch, tmp_path)
    result = _run(monkeypatch, tmp_path, (tmp_path.name, "--yes"))

    assert result.exit_code == 0, result.output
    assert "Project already exists" in result.output
    assert not (tmp_path / "project.godot").exists()


def test_create_select_prompt_declines_engine(monkeypatch, tmp_path) -> None:
    """版本选择问答 + csharp/非数字目录过滤 + 拒绝设置引擎."""
    _engines(
        monkeypatch,
        tmp_path,
        dirs=("4.8.2-stable", "4.7-stable-csharp", "logs"),
        local={"steam": {"path": "/opt/g", "version": "4.7-stable"}},
    )
    _patch_resolve(monkeypatch)
    result = _run(
        monkeypatch,
        tmp_path,
        ("named",),
        select="4.8.2-stable",
        confirm=False,
    )

    assert result.exit_code == 0, result.output
    godot_text = (tmp_path / "named" / "project.godot").read_text(encoding="utf-8")
    assert 'PackedStringArray("4.8", "Forward Plus")' in godot_text
    # 拒绝后不写引擎钉子
    assert not (tmp_path / "named" / ".engines-conf.json").exists()


def test_create_cancel_at_name_prompt(monkeypatch, tmp_path) -> None:
    """名称问答取消 (返回空) 时不创建任何文件."""
    _engines(monkeypatch, tmp_path)
    result = _run(monkeypatch, tmp_path, text=None)

    assert result.exit_code == 0, result.output
    assert not (tmp_path / "gdpm-project").exists()
    assert not (tmp_path / "project.godot").exists()


def test_create_cancel_at_version_prompt(monkeypatch, tmp_path) -> None:
    """版本问答取消时不创建项目."""
    _engines(monkeypatch, tmp_path)
    result = _run(monkeypatch, tmp_path, ("named",), text=None)

    assert result.exit_code == 0, result.output
    assert not (tmp_path / "named").exists()


def test_create_godot3_pads_patch_version(monkeypatch, tmp_path) -> None:
    """Godot 3 且版本缺 patch 位时补 .0."""
    _engines(monkeypatch, tmp_path)
    result = _run(monkeypatch, tmp_path, ("old",), text="3.6-stable")

    assert result.exit_code == 0, result.output
    godot_text = (tmp_path / "old" / "project.godot").read_text(encoding="utf-8")
    assert "config_version=4" in godot_text
    assert 'config/version="3.6.0"' in godot_text
    config_text = (tmp_path / "old" / "gdproject.toml").read_text(encoding="utf-8")
    assert 'godot = ">=3.6.0"' in config_text


def test_create_godot3_full_version_kept(monkeypatch, tmp_path) -> None:
    """Godot 3 且版本含 patch 位时原样写入."""
    _engines(monkeypatch, tmp_path)
    _run(monkeypatch, tmp_path, ("old",), text="3.6.2-stable")

    godot_text = (tmp_path / "old" / "project.godot").read_text(encoding="utf-8")
    assert 'config/version="3.6.2"' in godot_text


# ---------- 引擎设置 ----------


def test_create_auto_sets_engine_with_yes(monkeypatch, tmp_path) -> None:
    """-y 时按选中版本自动设置引擎钉子."""
    _engines(
        monkeypatch,
        tmp_path,
        local={"steam": {"path": "/opt/g", "version": "4.7-stable"}},
    )
    _patch_resolve(monkeypatch, binary="/opt/g/godot")
    result = _run(monkeypatch, tmp_path, ("--yes",))

    assert result.exit_code == 0, result.output
    assert "Engine: steam@4.7-stable" in result.output
    conf = json.loads(
        (tmp_path / "gdpm-project" / ".engines-conf.json").read_text(encoding="utf-8")
    )
    assert conf["godot"] == {
        "name": "steam",
        "version": "4.7-stable",
        "path": "/opt/g/godot",
    }


def test_create_confirm_sets_single_engine(monkeypatch, tmp_path) -> None:
    """交互确认 y 且仅一个匹配引擎时直接设置."""
    _engines(
        monkeypatch,
        tmp_path,
        local={"steam": {"path": "/opt/g", "version": "4.7-stable"}},
    )
    _patch_resolve(monkeypatch, binary="/opt/g/godot")
    result = _run(
        monkeypatch,
        tmp_path,
        ("named",),
        select="4.7-stable",
        confirm=True,
    )

    assert result.exit_code == 0, result.output
    conf = json.loads(
        (tmp_path / "named" / ".engines-conf.json").read_text(encoding="utf-8")
    )
    assert conf["godot"]["name"] == "steam"


def test_create_multi_engine_select(monkeypatch, tmp_path) -> None:
    """多个匹配引擎时二次问答选择其一."""
    _engines(
        monkeypatch,
        tmp_path,
        dirs=("4.7-stable",),
        local={"steam": {"path": "/opt/g", "version": "4.7-stable"}},
    )
    _patch_resolve(monkeypatch, binary="/opt/g/godot")
    result = _run(
        monkeypatch,
        tmp_path,
        ("named",),
        select=["4.7-stable", "steam@4.7-stable"],
        confirm=True,
    )

    assert result.exit_code == 0, result.output
    conf = json.loads(
        (tmp_path / "named" / ".engines-conf.json").read_text(encoding="utf-8")
    )
    assert conf["godot"]["name"] == "steam"


def test_create_engine_binary_missing_skips(monkeypatch, tmp_path) -> None:
    """引擎解析不到可执行文件时提示跳过."""
    _engines(
        monkeypatch,
        tmp_path,
        local={"steam": {"path": "/opt/g", "version": "4.7-stable"}},
    )
    _patch_resolve(monkeypatch, binary=None)
    result = _run(monkeypatch, tmp_path, ("--yes",))

    assert result.exit_code == 0, result.output
    assert "Skipping engine setup: engine not found" in result.output
    assert not (tmp_path / "gdpm-project" / ".engines-conf.json").exists()


# ---------- --open ----------


def test_create_open_uses_pinned_engine(monkeypatch, tmp_path) -> None:
    """--open 使用刚写入的项目钉子启动编辑器 (不回落读真实全局配置)."""
    _engines(
        monkeypatch,
        tmp_path,
        local={"steam": {"path": "/opt/g", "version": "4.7-stable"}},
    )
    monkeypatch.setattr("gdpm.cli.commands.create.get_default_engine", lambda: "")
    _patch_resolve(monkeypatch, binary="/opt/g/godot")
    calls = _patch_popen(monkeypatch, timeout=True)
    result = _run(monkeypatch, tmp_path, ("--yes", "--open"))

    assert result.exit_code == 0, result.output
    assert len(calls) == 1
    assert calls[0][0] == "/opt/g/godot"
    assert calls[0][1:3] == ["-e", "--path"]
    assert "Opening Godot..." in result.output


def test_create_open_uses_default_engine(monkeypatch, tmp_path) -> None:
    """无钉子时回退全局默认引擎."""
    _engines(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "gdpm.cli.commands.create.get_default_engine",
        lambda: "steam@4.7-stable",
    )
    _patch_resolve(monkeypatch, binary="/opt/g/godot")
    calls = _patch_popen(monkeypatch, ret=0)
    result = _run(monkeypatch, tmp_path, ("--yes", "--open"))

    assert result.exit_code == 0, result.output
    assert len(calls) == 1
    assert "Opening Godot..." in result.output


def test_create_open_without_engine(monkeypatch, tmp_path) -> None:
    """无任何引擎配置时跳过打开."""
    _engines(monkeypatch, tmp_path)
    monkeypatch.setattr("gdpm.cli.commands.create.get_default_engine", lambda: "")
    calls = _patch_popen(monkeypatch)
    result = _run(monkeypatch, tmp_path, ("--yes", "--open"))

    assert "Skipping open: no Godot engine configured" in result.output
    assert calls == []


def test_create_open_nonzero_exit_warns(monkeypatch, tmp_path) -> None:
    """编辑器立即以非零码退出时给出警告."""
    _engines(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "gdpm.cli.commands.create.get_default_engine",
        lambda: "steam@4.7-stable",
    )
    _patch_resolve(monkeypatch, binary="/opt/g/godot")
    _patch_popen(monkeypatch, ret=1)
    result = _run(monkeypatch, tmp_path, ("--yes", "--open"))

    assert "Godot exited with code 1" in result.output
    assert "Opening Godot..." not in result.output


def test_create_open_popen_error_warns(monkeypatch, tmp_path) -> None:
    """启动异常 (如二进制缺失) 时给出警告不崩溃."""
    _engines(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "gdpm.cli.commands.create.get_default_engine",
        lambda: "steam@4.7-stable",
    )
    _patch_resolve(monkeypatch, binary="/missing/godot")
    _patch_popen(monkeypatch, error=FileNotFoundError("no binary"))
    result = _run(monkeypatch, tmp_path, ("--yes", "--open"))

    assert result.exit_code == 0, result.output
    assert "Failed to open Godot: no binary" in result.output


def test_open_godot_corrupt_conf_falls_back(monkeypatch, tmp_path) -> None:
    """钉子文件损坏时回退默认引擎 (直接单测 helper)."""
    from gdpm.cli.commands.create import _open_godot

    (tmp_path / ".engines-conf.json").write_text("{ broken", encoding="utf-8")
    monkeypatch.setattr(
        "gdpm.cli.commands.create.get_default_engine",
        lambda: "steam@4.7-stable",
    )
    _patch_resolve(monkeypatch, binary="/opt/g/godot")
    calls = _patch_popen(monkeypatch, ret=0)

    _open_godot(tmp_path)

    assert len(calls) == 1
    assert calls[0][0] == "/opt/g/godot"
