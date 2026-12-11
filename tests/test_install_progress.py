"""
install 下载进度任务的渲染契约测试.

复现用户实测崩溃 (KeyError 'name'): TextColumn 按 {task.fields[name]} 渲染,
分片任务显形后若缺 name 字段, rich 刷新线程会直接抛 KeyError 导致下载中断.
"""

from __future__ import annotations

import io
import time

from rich.console import Console
from rich.progress import Progress, TextColumn

from gdpm.cli.commands.godot.install import (
    _create_download_tasks,
    _make_slice_handler,
)
from gdpm.utils.download import CHUNK_COUNT


def _wait_for_frame(buf: io.IOBase, predicate, *, deadline: float = 3.0) -> None:
    """轮询等待 Live 后台线程刷出满足条件的帧, 超时即失败.

    替代固定 sleep —— 慢机器多等、命中即退, 消除真实时间竞态 (维度5).
    Live 每帧追加到缓冲, 因此按目标状态而非内容稳定性判断.
    超时必须响亮失败, 否则未来新增调用点会静默超时成假绿.
    """
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        if predicate(buf.getvalue()):
            return
        time.sleep(0.05)
    # 超时必须自带失败信号, 防止未来新增调用点静默假绿
    raise AssertionError(
        f"frame not reached within {deadline}s: {buf.getvalue()[-200:]!r}"
    )


def _render_with_slice_updates() -> str:
    """用 install 同款结构渲染进度, 返回输出文本 (终端模式触发 Live 刷新)."""
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=True, width=80)
    with Progress(TextColumn("{task.fields[name]}"), console=console) as progress:
        slice_ids, task_id = _create_download_tasks(progress, "Godot 4.7-stable")
        handler = _make_slice_handler(progress, slice_ids)

        # 模拟首次分片回调 (定长显形) 与总进度推进
        handler(0, 250_000, 1_000_000)
        handler(1, 100_000, 1_000_000)
        progress.update(task_id, total=4_000_000, completed=350_000)

        # 用户崩溃发生在 Live 刷新线程: 等目标帧真的出现再断言
        _wait_for_frame(
            buf,
            lambda s: f"Slice 1/{CHUNK_COUNT}" in s and "Godot 4.7-stable" in s,
        )
    return buf.getvalue()


def test_slice_tasks_render_without_keyerror() -> None:
    """分片条显形后渲染不抛 KeyError 且行可见 (name 字段契约)."""
    out = _render_with_slice_updates()
    assert f"Slice 1/{CHUNK_COUNT}" in out
    assert "Godot 4.7-stable" in out


def test_slice_count_follows_constant(monkeypatch) -> None:
    """回退默认 CHUNK_COUNT 改为 8: 分片任务数量与标签自动跟随 (经 clamp_workers)."""
    monkeypatch.setattr("gdpm.utils.download.CHUNK_COUNT", 8)
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=80)
    with Progress(TextColumn("{task.fields[name]}"), console=console) as progress:
        slice_ids, _ = _create_download_tasks(progress, "Godot 4.7-stable")
        labels = [progress.tasks[int(tid)].description for tid in slice_ids]

    assert len(slice_ids) == 8
    assert labels == [f"Slice {i}/8" for i in range(1, 9)]


def test_workers_param_controls_task_count() -> None:
    """workers 参数 (parallel_downloads 配置值) 决定进度条分片行数."""
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=80)
    with Progress(TextColumn("{task.fields[name]}"), console=console) as progress:
        slice_ids, _ = _create_download_tasks(progress, "Godot 4.7-stable", workers=6)
        labels = [progress.tasks[int(tid)].description for tid in slice_ids]

    assert len(slice_ids) == 6
    assert labels == [f"Slice {i}/6" for i in range(1, 7)]


def test_fallback_hides_slice_tasks() -> None:
    """回退信号 (index=None) 收起分片条, 输出不再含 Slice 行."""
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=True, width=80)
    with Progress(TextColumn("{task.fields[name]}"), console=console) as progress:
        slice_ids, task_id = _create_download_tasks(progress, "Godot 4.7-stable")
        handler = _make_slice_handler(progress, slice_ids)

        handler(0, 250_000, 1_000_000)  # 先显形
        handler(None, 0, 0)  # 回退信号收起
        progress.update(task_id, total=1_000_000, completed=250_000)
        _wait_for_frame(buf, lambda s: "Godot 4.7-stable" in s and "Slice" not in s)

    out = buf.getvalue()
    assert "Godot 4.7-stable" in out
    assert "Slice" not in out


def test_workers_clamped_to_max_slices() -> None:
    """workers=64 超过硬上限: 进度条仍按 32 片创建, 标签联动."""
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=80)
    with Progress(TextColumn("{task.fields[name]}"), console=console) as progress:
        slice_ids, _ = _create_download_tasks(progress, "Godot 4.7-stable", workers=64)
        labels = [progress.tasks[int(tid)].description for tid in slice_ids]

    assert len(slice_ids) == 32
    assert labels[0] == "Slice 1/32"
    assert labels[-1] == "Slice 32/32"


def test_task_name_styles() -> None:
    """样式随字段走: 切片标签灰色, 总条保持 bold blue (模板无色)."""
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=80)
    with Progress(TextColumn("{task.fields[name]}"), console=console) as progress:
        slice_ids, task_id = _create_download_tasks(progress, "Godot 4.7-stable")

        assert "[grey50]" in progress.tasks[int(slice_ids[0])].fields["name"]
        assert "[/grey50]" in progress.tasks[int(slice_ids[-1])].fields["name"]
        assert "[bold blue]" in progress.tasks[int(task_id)].fields["name"]
        # description 保持纯文本 (测试与回退逻辑依赖)
        assert progress.tasks[int(slice_ids[0])].description == "Slice 1/4"


def test_total_bar_on_first_row() -> None:
    """主进度条渲染在首行, 分片条在其下方 (任务按添加顺序渲染)."""
    out = _render_with_slice_updates()

    assert out.index("Godot 4.7-stable") < out.index("Slice 1/")
