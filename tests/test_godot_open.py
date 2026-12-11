"""
gdpm godot open 按 ID 启动测试.

open 支持可选 ID (Name@Version) 一次性指定引擎: 不读项目配置、
不写任何配置; 非法格式与不存在的引擎被拒绝且不启动进程.
"""

from __future__ import annotations

import json

from click.testing import CliRunner

from gdpm.cli.commands.godot.open import godot_open


# pylint: disable-next=too-few-public-methods
class _FakeProc:
    """Popen 替身: wait 返回 None 表示启动成功仍在运行."""

    def wait(self, timeout: float | None = None) -> None:
        return None


def _no_launch(*args: object, **kwargs: object) -> object:
    raise AssertionError("process should not be launched")


def test_open_by_id_launches_resolved_engine(tmp_path, monkeypatch) -> None:
    """显式 ID: 经 resolve_engine_id 解析并启动, 完全跳过项目配置."""
    conf = tmp_path / ".engines-conf.json"
    conf.write_text(
        json.dumps(
            {"godot": {"name": "conf-engine", "version": "1.0", "path": "/conf/Godot"}}
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.find_project_root", lambda: tmp_path
    )
    captured: dict[str, str] = {}

    def _resolve(engine_id: str, *, example: str) -> tuple[str, str, str]:
        captured.update(engine_id=engine_id, example=example)
        return ("gdpm-godot", "4.7-stable-csharp", "/resolved/Godot")

    monkeypatch.setattr("gdpm.cli.commands.godot.open.resolve_engine_id", _resolve)
    launched: dict[str, list[str]] = {}
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.subprocess.Popen",
        lambda args, **kwargs: launched.update(args=args) or _FakeProc(),
    )

    result = CliRunner().invoke(godot_open, ["gdpm-godot@4.7-stable-csharp"])

    assert result.exit_code == 0
    assert "Opening gdpm-godot@4.7-stable-csharp" in result.output
    assert "Opened gdpm-godot@4.7-stable-csharp" in result.output
    # ID 与示例原样传递 (C# 后缀不丢), 解析优先于项目配置
    assert captured["engine_id"] == "gdpm-godot@4.7-stable-csharp"
    assert "gdpm godot open" in captured["example"]
    assert launched["args"][0] == "/resolved/Godot"
    assert "-e" in launched["args"]
    assert str(tmp_path) in launched["args"]


def test_open_invalid_id_format_rejected(tmp_path, monkeypatch) -> None:
    """缺 @ 的输入按 Name@Version 格式拒绝, 不启动进程."""
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.find_project_root", lambda: tmp_path
    )
    monkeypatch.setattr("gdpm.cli.commands.godot.open.subprocess.Popen", _no_launch)

    result = CliRunner().invoke(godot_open, ["4.7-stable"])

    assert result.exit_code == 0
    assert "Invalid format" in result.output
    assert "Name@Version" in result.output
    # 示例命令带本命令上下文
    assert "gdpm godot open gdpm-godot@4.7-stable" in result.output


def test_open_unknown_engine_rejected(tmp_path, monkeypatch) -> None:
    """find_engine 找不到的引擎拒绝启动, 并提示 list -id."""
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.find_project_root", lambda: tmp_path
    )
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.common.find_engine", lambda name, version: None
    )
    monkeypatch.setattr("gdpm.cli.commands.godot.open.subprocess.Popen", _no_launch)

    result = CliRunner().invoke(godot_open, ["ghost@9.9"])

    assert result.exit_code == 0
    assert "not found" in result.output
    assert "list -id" in result.output


def test_open_without_id_uses_project_conf(tmp_path, monkeypatch) -> None:
    """无 ID 时保持原行为: 走项目 .engines-conf.json, 不碰 find_engine."""
    conf = tmp_path / ".engines-conf.json"
    conf.write_text(
        json.dumps(
            {"godot": {"name": "conf-engine", "version": "1.0", "path": "/conf/Godot"}}
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.find_project_root", lambda: tmp_path
    )
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.common.find_engine",
        lambda name, version: (_ for _ in ()).throw(AssertionError("unused")),
    )
    launched: dict[str, list[str]] = {}
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.subprocess.Popen",
        lambda args, **kwargs: launched.update(args=args) or _FakeProc(),
    )

    result = CliRunner().invoke(godot_open, [])

    assert result.exit_code == 0
    assert "Opening conf-engine@1.0" in result.output
    assert launched["args"][0] == "/conf/Godot"


# ---------- 无 ID 分支: 配置回退 / 默认引擎 / 错误提示 ----------


def _patch_root_conf(tmp_path, monkeypatch, binary_path: str) -> None:
    """写入项目钉子并打桩项目根."""
    (tmp_path / ".engines-conf.json").write_text(
        json.dumps({"godot": {"name": "eng", "version": "1.0", "path": binary_path}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.find_project_root", lambda: tmp_path
    )


def _patch_default(monkeypatch, default_id: str, resolved: str | None):
    """打桩全局默认引擎与路径解析, 返回解析调用记录."""
    monkeypatch.setattr(
        "gdpm.config.global_config.get_default_engine", lambda: default_id
    )
    calls: list[tuple[str, str]] = []

    def _resolve(name: str, version: str) -> str | None:
        calls.append((name, version))
        return resolved

    monkeypatch.setattr("gdpm.cli.commands.godot.open.resolve_engine_path", _resolve)
    return calls


def _launch_recorder(monkeypatch, wait_ret=None, output: bytes = b""):
    """打桩 Popen: 记录命令、可选回写输出并指定 wait 返回值."""

    # pylint: disable-next=too-few-public-methods
    class _Proc:
        def wait(self, timeout: float | None = None) -> int | None:
            del timeout
            return wait_ret

    launched: dict[str, list[str]] = {}

    def _popen(args, **kwargs):
        launched["args"] = list(args)
        stdout = kwargs.get("stdout")
        if stdout is not None and output:
            stdout.write(output)
            stdout.flush()
        return _Proc()

    monkeypatch.setattr("gdpm.cli.commands.godot.open.subprocess.Popen", _popen)
    return launched


def test_open_corrupt_conf_falls_back_to_default(tmp_path, monkeypatch) -> None:
    """钉子文件损坏时回退全局默认引擎."""
    (tmp_path / ".engines-conf.json").write_text("{ broken", encoding="utf-8")
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.find_project_root", lambda: tmp_path
    )
    _patch_default(monkeypatch, "steam@4.7-stable", "/default/Godot")
    launched = _launch_recorder(monkeypatch)

    result = CliRunner().invoke(godot_open, [])

    assert result.exit_code == 0, result.output
    assert launched["args"][0] == "/default/Godot"
    assert "Opening steam@4.7-stable" in result.output
    assert "Opened steam@4.7-stable" in result.output


def test_open_no_conf_uses_default_engine(tmp_path, monkeypatch) -> None:
    """无钉子文件时直接走全局默认引擎."""
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.find_project_root", lambda: tmp_path
    )
    _patch_default(monkeypatch, "steam@4.7-stable", "/default/Godot")
    launched = _launch_recorder(monkeypatch)

    result = CliRunner().invoke(godot_open, [])

    assert result.exit_code == 0, result.output
    assert launched["args"][0] == "/default/Godot"


def test_open_without_any_engine_shows_error(tmp_path, monkeypatch) -> None:
    """无钉子且无默认引擎时给出错误指引, 不启动进程."""
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.find_project_root", lambda: tmp_path
    )
    _patch_default(monkeypatch, "", None)
    monkeypatch.setattr("gdpm.cli.commands.godot.open.subprocess.Popen", _no_launch)

    result = CliRunner().invoke(godot_open, [])

    assert result.exit_code == 0, result.output
    assert "No Godot engine configured." in result.output
    assert "gdpm godot list -id" in result.output


def test_open_default_id_without_at_sign(tmp_path, monkeypatch) -> None:
    """默认引擎 id 缺 @ 时不崩溃, 按 (id, 空版本) 解析."""
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.find_project_root", lambda: tmp_path
    )
    calls = _patch_default(monkeypatch, "solo", "/default/Godot")
    launched = _launch_recorder(monkeypatch)

    result = CliRunner().invoke(godot_open, [])

    assert result.exit_code == 0, result.output
    assert calls == [("solo", "")]
    assert launched["args"][0] == "/default/Godot"
    assert "Opening solo@" in result.output


# ---------- --run / .app 包 ----------


def test_open_run_omits_editor_flag(tmp_path, monkeypatch) -> None:
    """--run 只给项目目录, 不带 -e."""
    _patch_root_conf(tmp_path, monkeypatch, "/conf/Godot")
    launched = _launch_recorder(monkeypatch)

    result = CliRunner().invoke(godot_open, ["--run"])

    assert result.exit_code == 0, result.output
    assert launched["args"] == ["/conf/Godot", "--path", str(tmp_path)]
    assert "-e" not in launched["args"]


def test_open_app_bundle_resolves_macos_binary(tmp_path, monkeypatch) -> None:
    """.app 包深入 Contents/MacOS/Godot 取真实二进制."""
    app = tmp_path / "Godot.app"
    macos_bin = app / "Contents" / "MacOS" / "Godot"
    macos_bin.parent.mkdir(parents=True)
    macos_bin.write_bytes(b"")
    _patch_root_conf(tmp_path, monkeypatch, str(app))
    launched = _launch_recorder(monkeypatch)

    result = CliRunner().invoke(godot_open, [])

    assert launched["args"][0] == str(macos_bin)
    assert "Opened eng@1.0" in result.output


def test_open_app_bundle_falls_back_to_stem_binary(tmp_path, monkeypatch) -> None:
    """无 Godot 时回退同名二进制 (Godot_mono.app)."""
    app = tmp_path / "Godot_mono.app"
    macos_bin = app / "Contents" / "MacOS" / "Godot_mono"
    macos_bin.parent.mkdir(parents=True)
    macos_bin.write_bytes(b"")
    _patch_root_conf(tmp_path, monkeypatch, str(app))
    launched = _launch_recorder(monkeypatch)

    CliRunner().invoke(godot_open, [])

    assert launched["args"][0] == str(macos_bin)


def test_open_app_bundle_without_binary_keeps_path(tmp_path, monkeypatch) -> None:
    """.app 内无二进制时保留原路径 (由启动失败分支兜底)."""
    app = tmp_path / "Godot.app"
    (app / "Contents").mkdir(parents=True)
    _patch_root_conf(tmp_path, monkeypatch, str(app))
    launched = _launch_recorder(monkeypatch, wait_ret=1, output=b"no binary")

    result = CliRunner().invoke(godot_open, [])

    assert launched["args"][0] == str(app)
    assert "Godot exited with code 1" in result.output


# ---------- 启动结果处理 ----------


def test_open_popen_failure_reports_error(tmp_path, monkeypatch) -> None:
    """Popen 异常时输出错误而非崩溃."""

    def _boom(*args, **kwargs):
        del args, kwargs
        raise OSError("boom")

    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.find_project_root", lambda: tmp_path
    )
    _patch_root_conf(tmp_path, monkeypatch, "/conf/Godot")
    monkeypatch.setattr("gdpm.cli.commands.godot.open.subprocess.Popen", _boom)

    result = CliRunner().invoke(godot_open, [])

    assert result.exit_code == 0, result.output
    assert "Failed to open Godot: boom" in result.output
    assert "Opened" not in result.output


def test_open_nonzero_exit_prints_output_tail(tmp_path, monkeypatch) -> None:
    """启动失败回显输出尾部 (最多 20 行) 并带退出码."""
    _patch_root_conf(tmp_path, monkeypatch, "/conf/Godot")
    lines = b"".join(f"line-{i:02d}\n".encode() for i in range(1, 26))
    launched = _launch_recorder(monkeypatch, wait_ret=3, output=lines)

    result = CliRunner().invoke(godot_open, [])

    assert launched["args"][0] == "/conf/Godot"
    assert "line-25" in result.output
    assert "line-06" in result.output
    assert "line-05" not in result.output
    assert "line-01" not in result.output
    assert "Error: Godot exited with code 3" in result.output
    assert "Opened" not in result.output


def test_open_zero_exit_prints_output(tmp_path, monkeypatch) -> None:
    """秒内自行退出且成功时补打其输出."""
    _patch_root_conf(tmp_path, monkeypatch, "/conf/Godot")
    _launch_recorder(monkeypatch, wait_ret=0, output=b"script done\n")

    result = CliRunner().invoke(godot_open, ["--run"])

    assert result.exit_code == 0, result.output
    assert "script done" in result.output
    assert "Opened eng@1.0" in result.output


def test_open_wait_timeout_means_still_running(tmp_path, monkeypatch) -> None:
    """编辑器持续运行 (wait 超时抛 TimeoutExpired) → 视为正常启动 (123-124)."""
    import subprocess

    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.find_project_root", lambda: tmp_path
    )
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.resolve_engine_id",
        lambda engine_id, example="": ("eng", "1.0", "/bin/godot"),
    )

    # pylint: disable-next=too-few-public-methods
    class _TimeoutProc:
        def wait(self, timeout: float | None = None) -> int | None:
            raise subprocess.TimeoutExpired(cmd="godot", timeout=timeout or 1)

    monkeypatch.setattr(
        "gdpm.cli.commands.godot.open.subprocess.Popen",
        lambda *args, **kwargs: _TimeoutProc(),
    )

    result = CliRunner().invoke(godot_open, ["eng@1.0"])

    assert result.exit_code == 0, result.output
    assert "Opened eng@1.0" in result.output
