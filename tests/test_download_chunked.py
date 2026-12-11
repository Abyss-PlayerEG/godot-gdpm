"""
download_file_chunked 分片下载测试.

用本地 HTTP 服务器验证: 4 片并行内容正确, 进度回调到满,
不支持 Range 时回退单流, 原 download_file 行为不变;
韧性路径: HEAD 探测抛异常被吞回退、Range 假象 (回 200) 报错回退、
切片中途失败清理半成品并回退、字节数与 total 不符报 incomplete 并清理.
"""

from __future__ import annotations

import itertools
import math
import threading
from concurrent.futures import ThreadPoolExecutor as _RealExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Self

import pytest

from gdpm.utils.download import CHUNK_COUNT, download_file, download_file_chunked

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Future
    from pathlib import Path

PAYLOAD = bytes(range(256)) * 4096  # 1 MiB, 可被 4 整除

_RANGE_SEQ_LOCK = threading.Lock()  # Range 请求到达序号的跨线程保护


class _RangeHandler(BaseHTTPRequestHandler):
    """支持 Range 的最小 HTTP 处理器, 故障变体由类属性开关控制."""

    payload = PAYLOAD
    support_range = True
    head_broken = False  # HEAD 不回响应即断连 (探测阶段抛异常)
    range_ignored = False  # HEAD 声称支持 Range, Range 请求却回 200 全量
    fail_range_at: int | None = None  # 第 N 个 Range 请求不回响应即断连
    oversized_range = False  # Range 请求回整个文件 (写入超出声称 total)
    short_body: int | None = None  # 自洽短 body: 少发字节且 Content-Length 自洽
    _range_seq = 0  # Range 请求到达序号, 跨连接共享, 由 _RANGE_SEQ_LOCK 保护

    def log_message(self, *args: object) -> None:
        pass

    @classmethod
    def _next_range_seq(cls) -> int:
        with _RANGE_SEQ_LOCK:
            cls._range_seq += 1
            return cls._range_seq

    def do_HEAD(self) -> None:
        if self.head_broken:
            # 不回响应直接断连: 客户端探测阶段抛异常, 用于验证吞异常回退
            # pylint: disable-next=attribute-defined-outside-init
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.payload)))
        if self.support_range:
            self.send_header("Accept-Ranges", "bytes")
        self.end_headers()

    def do_GET(self) -> None:
        rng = self.headers.get("Range")
        if rng and self.support_range:
            if (
                self.fail_range_at is not None
                and self._next_range_seq() == self.fail_range_at
            ):
                # 第 N 个 Range 请求: 不回响应直接断连 (切片传输层报错)
                # pylint: disable-next=attribute-defined-outside-init
                self.close_connection = True
                return
            if self.range_ignored:
                # 声称支持 Range, 对 Range 请求却回 200 全量 (假象)
                self.send_response(200)
                self.send_header("Content-Length", str(len(self.payload)))
                self.end_headers()
                self.wfile.write(self.payload)
                return
            spec = rng.split("=", 1)[1]
            start_s, end_s = spec.split("-", 1)
            start = int(start_s)
            end = int(end_s)
            part = self.payload[start : end + 1]
            if self.oversized_range:
                part = self.payload  # 声称按 Range 返回, 实际回整个文件
            if self.short_body is not None:
                part = part[: self.short_body]  # 少发但长度字段与实发一致
            self.send_response(206)
            self.send_header(
                "Content-Range", f"bytes {start}-{end}/{len(self.payload)}"
            )
            self.send_header("Content-Length", str(len(part)))
            self.end_headers()
            self.wfile.write(part)
        else:
            body = self.payload
            if self.short_body is not None:
                body = body[: self.short_body]
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


def _serve(
    support_range: bool,
    *,
    head_broken: bool = False,
    range_ignored: bool = False,
    fail_range_at: int | None = None,
    oversized_range: bool = False,
    short_body: int | None = None,
) -> tuple[ThreadingHTTPServer, str]:
    handler = type(
        "Handler",
        (_RangeHandler,),
        {
            "support_range": support_range,
            "head_broken": head_broken,
            "range_ignored": range_ignored,
            "fail_range_at": fail_range_at,
            "oversized_range": oversized_range,
            "short_body": short_body,
        },
    )
    # 8 片并发连接突发需要更大 backlog (默认 5 会偶发拒绝连接);
    # 仅在构造期间生效, 随即还原, 不污染整个测试会话 (维度6)
    original_queue_size = ThreadingHTTPServer.request_queue_size
    ThreadingHTTPServer.request_queue_size = 32
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    finally:
        ThreadingHTTPServer.request_queue_size = original_queue_size
    threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    ).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/file.bin"
    return server, url


def test_chunked_download_content(tmp_path: Path) -> None:
    """4 片并行下载后文件内容与源完全一致."""
    server, url = _serve(support_range=True)
    try:
        path = download_file_chunked(url, tmp_path)
    finally:
        server.shutdown()
    assert path.read_bytes() == PAYLOAD


def test_progress_reaches_total(tmp_path: Path) -> None:
    """进度回调最终达到总字节数."""
    server, url = _serve(support_range=True)
    calls: list[tuple[int, int]] = []
    try:
        download_file_chunked(
            url, tmp_path, on_progress=lambda d, t, s: calls.append((d, t))
        )
    finally:
        server.shutdown()
    assert calls
    assert calls[-1] == (len(PAYLOAD), len(PAYLOAD))


def test_fallback_without_range(tmp_path: Path) -> None:
    """服务器不支持 Range 时回退单流下载, 内容仍正确."""
    server, url = _serve(support_range=False)
    try:
        path = download_file_chunked(url, tmp_path)
    finally:
        server.shutdown()
    assert path.read_bytes() == PAYLOAD


def test_plain_download_unchanged(tmp_path: Path) -> None:
    """保留的单流 download_file 行为不回归."""
    server, url = _serve(support_range=True)
    try:
        path = download_file(url, tmp_path)
    finally:
        server.shutdown()
    assert path.read_bytes() == PAYLOAD


def test_on_slice_reports_every_slice(tmp_path: Path) -> None:
    """分片回调: 4 个序号齐全, 每片终值等于片长, 片长之和等于总量."""
    server, url = _serve(support_range=True)
    events: list[tuple[int, int, int]] = []
    try:
        path = download_file_chunked(
            url, tmp_path, on_slice=lambda i, d, t: events.append((i, d, t))
        )
    finally:
        server.shutdown()

    assert path.read_bytes() == PAYLOAD
    indices = {i for i, _, _ in events}
    assert indices == set(range(CHUNK_COUNT))

    # 每片最后一次回调: 已下载 == 片长; 各片长之和 == 总量; 进度单调不减
    final: dict[int, tuple[int, int]] = {}
    last_seen: dict[int, int] = {}
    for i, done, total in events:
        final[i] = (done, total)
        assert i not in last_seen or done >= last_seen[i]
        last_seen[i] = done
    for done, total in final.values():
        assert done == total
    assert sum(t for _, t in final.values()) == len(PAYLOAD)


def test_on_slice_sentinel_on_fallback(tmp_path: Path) -> None:
    """服务器不支持 Range: 只收到 index=None 回退信号, 无分片事件."""
    server, url = _serve(support_range=False)
    events: list[int | None] = []
    try:
        path = download_file_chunked(
            url, tmp_path, on_slice=lambda i, d, t: events.append(i)
        )
    finally:
        server.shutdown()

    assert path.read_bytes() == PAYLOAD
    assert events == [None]


def test_chunk_count_constant_drives_slicing(tmp_path: Path, monkeypatch) -> None:
    """CHUNK_COUNT 改为 8: 分片数、片长切分与回调序号自动跟随."""
    monkeypatch.setattr("gdpm.utils.download.CHUNK_COUNT", 8)
    server, url = _serve(support_range=True)
    events: list[tuple[int, int, int]] = []
    try:
        path = download_file_chunked(
            url, tmp_path, on_slice=lambda i, d, t: events.append((i, d, t))
        )
    finally:
        server.shutdown()

    assert path.read_bytes() == PAYLOAD
    indices = {i for i, _, _ in events}
    assert indices == set(range(8))
    final = {i: (d, t) for i, d, t in events}
    assert sum(t for _, t in final.values()) == len(PAYLOAD)


def test_workers_param_overrides_default(tmp_path: Path) -> None:
    """workers 参数 (parallel_downloads 配置值) 直接决定分片数."""
    server, url = _serve(support_range=True)
    events: list[int] = []
    try:
        path = download_file_chunked(
            url, tmp_path, workers=8, on_slice=lambda i, d, t: events.append(i)
        )
    finally:
        server.shutdown()

    assert path.read_bytes() == PAYLOAD
    assert {i for i in events if i is not None} == set(range(8))


def test_keyboard_interrupt_cleans_partial(tmp_path: Path, monkeypatch) -> None:
    """Ctrl+C: 主线程取消时半成品即删, KeyboardInterrupt 原样上抛."""

    # pylint: disable-next=too-few-public-methods
    class _KIResult:
        def __init__(self, fut: object) -> None:
            self._fut = fut

        def result(self, timeout: object = None) -> object:
            raise KeyboardInterrupt

    class _InterruptingExecutor:
        """真线程池 + 主线程首次 result() 即抛 KI (模拟 Ctrl+C 落在等待点)."""

        def __init__(self, max_workers: int | None = None) -> None:
            self._pool = _RealExecutor(max_workers=max_workers)

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *exc: object) -> None:
            self.shutdown(wait=True)

        def submit(self, fn: object, *args: object, **kwargs: object) -> _KIResult:
            return _KIResult(self._pool.submit(fn, *args, **kwargs))

        def shutdown(self, wait: bool = True, cancel_futures: bool = False) -> None:
            self._pool.shutdown(wait=wait, cancel_futures=cancel_futures)

    monkeypatch.setattr("gdpm.utils.download.ThreadPoolExecutor", _InterruptingExecutor)
    server, url = _serve(support_range=True)
    try:
        with pytest.raises(KeyboardInterrupt):
            download_file_chunked(url, tmp_path)
    finally:
        server.shutdown()

    assert not (tmp_path / "file.bin").exists()


def test_clamp_workers_bounds() -> None:
    """生效并行度: 空值回退默认, 负数收敛 1, 超上限按 32 计."""
    from gdpm.utils.download import MAX_SLICES, clamp_workers

    assert clamp_workers(None) == CHUNK_COUNT
    assert clamp_workers(0) == CHUNK_COUNT  # 0 为 falsy, 走默认回退
    assert clamp_workers(-5) == 1
    assert clamp_workers(12) == 12
    assert clamp_workers(32) == 32
    assert clamp_workers(64) == MAX_SLICES == 32


def test_workers_clamped_to_max_slices(tmp_path: Path) -> None:
    """workers=64: 真实下载也只切 32 片 (配置超过上限按 32 计)."""
    server, url = _serve(support_range=True)
    events: list[int] = []
    try:
        path = download_file_chunked(
            url, tmp_path, workers=64, on_slice=lambda i, d, t: events.append(i)
        )
    finally:
        server.shutdown()

    assert path.read_bytes() == PAYLOAD
    assert {i for i in events if i is not None} == set(range(32))


def test_plain_download_on_progress_args(tmp_path: Path) -> None:
    """单流下载的 on_progress: 逐块调用, 递增, total 恒为文件大小."""
    server, url = _serve(support_range=True)
    calls: list[tuple[int, int, float]] = []
    try:
        path = download_file(
            url, tmp_path, on_progress=lambda d, t, s: calls.append((d, t, s))
        )
    finally:
        server.shutdown()

    assert path.read_bytes() == PAYLOAD
    assert calls
    assert all(total == len(PAYLOAD) for _, total, _ in calls)
    downloaded_seq = [done for done, _, _ in calls]
    assert downloaded_seq[0] > 0
    assert all(a < b for a, b in itertools.pairwise(downloaded_seq))
    assert downloaded_seq[-1] == len(PAYLOAD)
    assert all(math.isfinite(speed) and speed >= 0 for _, _, speed in calls)


def test_head_probe_error_falls_back_to_single_stream(tmp_path: Path) -> None:
    """HEAD 探测抛异常被吞: 不进入分片, 发回退信号后单流下载仍成功."""
    server, url = _serve(support_range=True, head_broken=True)
    events: list[int | None] = []
    try:
        path = download_file_chunked(
            url, tmp_path, on_slice=lambda i, d, t: events.append(i)
        )
    finally:
        server.shutdown()

    assert path.read_bytes() == PAYLOAD
    assert events == [None]


def test_range_ignored_raises_and_falls_back(tmp_path: Path, monkeypatch) -> None:
    """Range 请求被回 200: 切片抛 range request failed OSError, 回退单流后内容仍正确."""
    captured: list[BaseException] = []

    # pylint: disable-next=too-few-public-methods
    class _ErrResult:
        """future.result() 包装: 记录上抛的切片异常后原样重抛."""

        def __init__(self, fut: Future[object]) -> None:
            self._fut = fut

        def result(self, timeout: object = None) -> object:
            try:
                return self._fut.result()
            except BaseException as exc:
                captured.append(exc)
                raise

    class _ErrExecutor:
        """真线程池: 让 future.result() 抛出的切片异常可被测试观测."""

        def __init__(self, max_workers: int | None = None) -> None:
            self._pool = _RealExecutor(max_workers=max_workers)

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *exc: object) -> None:
            self.shutdown()

        def submit(self, fn: object, *args: object, **kwargs: object) -> _ErrResult:
            return _ErrResult(self._pool.submit(fn, *args, **kwargs))

        def shutdown(self, wait: bool = True, cancel_futures: bool = False) -> None:
            self._pool.shutdown(wait=wait, cancel_futures=cancel_futures)

    monkeypatch.setattr("gdpm.utils.download.ThreadPoolExecutor", _ErrExecutor)
    server, url = _serve(support_range=True, range_ignored=True)
    try:
        path = download_file_chunked(url, tmp_path)
    finally:
        server.shutdown()

    assert path.read_bytes() == PAYLOAD
    range_errors = [
        exc
        for exc in captured
        if isinstance(exc, OSError) and "range request failed: HTTP 200" in str(exc)
    ]
    assert range_errors, f"未捕获到 range request failed 异常: {captured!r}"


def test_slice_failure_cleans_partial_and_falls_back(
    tmp_path: Path, monkeypatch
) -> None:
    """第 2 个 Range 断连: 清理半成品 + 回退信号 + 单流回退成功."""
    real_download_file = download_file
    fallback_probe: list[bool] = []

    def _spy_download_file(
        url: str,
        dest: Path,
        *,
        filename: str = "",
        on_progress: Callable[[int, int, float], None] | None = None,
        timeout: float = 300,
        verify: bool = True,
    ) -> Path:
        fallback_probe.append(bool(filename) and (dest / filename).exists())
        return real_download_file(
            url,
            dest,
            filename=filename,
            on_progress=on_progress,
            timeout=timeout,
            verify=verify,
        )

    monkeypatch.setattr("gdpm.utils.download.download_file", _spy_download_file)
    server, url = _serve(support_range=True, fail_range_at=2)
    events: list[int | None] = []
    try:
        path = download_file_chunked(
            url, tmp_path, on_slice=lambda i, d, t: events.append(i)
        )
    finally:
        server.shutdown()

    assert path.read_bytes() == PAYLOAD  # ① 回退后最终文件完整
    assert events and events[-1] is None  # ② 回退信号最后发出
    assert events.count(None) == 1
    assert fallback_probe == [False]  # ③ 回退入口处半成品已删
    assert {p.name for p in tmp_path.iterdir()} == {"file.bin"}


def test_oversized_slice_raises_incomplete_and_cleans(tmp_path: Path) -> None:
    """Range 响应超出声称 total: 尺寸不符报 incomplete download 且半成品被清理."""
    server, url = _serve(support_range=True, oversized_range=True)
    try:
        with pytest.raises(OSError, match=r"incomplete download: \d+/\d+ bytes"):
            download_file_chunked(url, tmp_path)
    finally:
        server.shutdown()

    assert not (tmp_path / "file.bin").exists()


def test_short_body_reported_as_incomplete(tmp_path: Path) -> None:
    """自洽短 body: 切片收不满 → 回退单流仍短 → 按 HEAD 总量报 incomplete 并清理.

    服务器每个响应都自洽 (Content-Length 与实发一致) 但少于 HEAD 声称的
    总量 —— 旧实现靠 truncate 预分配使 stat 恒等于 total, 损坏文件静默通过.
    """
    server, url = _serve(support_range=True, short_body=1000)
    try:
        with pytest.raises(OSError, match="incomplete download"):
            download_file_chunked(url, tmp_path, filename="short.bin", workers=8)
    finally:
        server.shutdown()
    assert not (tmp_path / "short.bin").exists()


def test_no_range_short_body_reported_as_incomplete(tmp_path: Path) -> None:
    """无 Range 支持的回退腿: 短 body 仍按 HEAD 总量校验并清理 (240-241)."""
    server, url = _serve(support_range=False, short_body=1000)
    try:
        with pytest.raises(OSError, match="incomplete download"):
            download_file_chunked(
                url, tmp_path, filename="short-norange.bin", workers=4
            )
    finally:
        server.shutdown()
    assert not (tmp_path / "short-norange.bin").exists()
