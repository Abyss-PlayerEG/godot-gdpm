"""
自建镜像单通道下载测试.

客户端唯一通道 = constants.GODOT_DOWNLOAD_MIRROR (官方 URL 已从 gdpm 移除),
回源与 GitHub 中继由 Worker 服务端处理; 本文件覆盖 install 的单次下载编排:
成功装机、失败报错、404 友好指引, 全程无切换/回退行为.
"""

from __future__ import annotations

import zipfile
from types import SimpleNamespace
from typing import TYPE_CHECKING

import httpx
from click.testing import CliRunner

from gdpm.cli.commands.godot.common import build_download_url
from gdpm.cli.commands.godot.install import godot_install

if TYPE_CHECKING:
    from pathlib import Path


def _not_found() -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://mirror.test/x.zip")
    response = httpx.Response(404, request=request)
    return httpx.HTTPStatusError("404", request=request, response=response)


def test_url_is_mirror_with_official_query() -> None:
    """镜像 base + 官方同款 query 形态."""
    url = build_download_url("4.3-stable")
    assert url.startswith(
        "https://godot-download.playereg.top/?version=4.3&flavor=stable"
    )
    assert "slug=" in url and "platform=" in url


def _patch_install(
    tmp_path: Path,
    monkeypatch,
    download_error: Exception | None,
    calls: list[dict],
    *,
    invalid_zip: bool = False,
    error_after_write: bool = False,
    fire_progress: bool = False,
) -> None:
    """隔离引擎目录, 打桩唯一下载通道与分片下载 (假 zip 让解压链走通)."""
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.install.get_engines_dir", lambda: tmp_path
    )
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.install.read_global_config",
        lambda: SimpleNamespace(parallel_downloads=2),
    )
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.install.build_download_url",
        lambda tag, csharp: "https://mirror.test/x.zip",
    )

    def _fake_download(
        url: str,
        dest: Path,
        *,
        filename: str = "",
        **kwargs,
    ) -> Path:
        calls.append({"url": url, "verify": kwargs.get("verify")})
        if download_error is not None and not error_after_write:
            raise download_error
        dest.mkdir(parents=True, exist_ok=True)
        zip_path = dest / filename
        if invalid_zip:
            zip_path.write_bytes(b"this is not a zip file")
        else:
            with zipfile.ZipFile(zip_path, "w") as archive:
                archive.writestr("Godot_fake", "fake")
        if fire_progress:
            callback = kwargs.get("on_progress")
            if callback:
                callback(500, 1000, 0.0)
                callback(1000, 1000, 0.0)
        if error_after_write:
            raise download_error or RuntimeError("network down")
        return zip_path

    monkeypatch.setattr(
        "gdpm.cli.commands.godot.install.download_file_chunked", _fake_download
    )


def test_single_download_succeeds(tmp_path: Path, monkeypatch) -> None:
    """唯一通道单次下载即成功, 无任何切换/官方/GitHub 字样."""
    calls: list[dict] = []
    _patch_install(tmp_path, monkeypatch, None, calls)

    result = CliRunner().invoke(godot_install, ["4.3"])

    assert result.exit_code == 0
    assert "Installed Godot 4.3-stable" in result.output
    assert len(calls) == 1
    assert calls[0]["url"] == "https://mirror.test/x.zip"
    for absent in ("switching", "GitHub", "Official", "candidate"):
        assert absent not in result.output, absent


def test_download_failure_reported(tmp_path: Path, monkeypatch) -> None:
    """镜像失败: 直接报错, 恰好一次尝试, 无半成品."""
    calls: list[dict] = []
    _patch_install(tmp_path, monkeypatch, RuntimeError("mirror down"), calls)

    result = CliRunner().invoke(godot_install, ["4.3"])

    assert result.exit_code == 0
    assert "Download failed: mirror down" in result.output
    assert len(calls) == 1


def test_404_keeps_friendly_message(tmp_path: Path, monkeypatch) -> None:
    """404 (真·版本不存在): 保留 not found + list -r 指引."""
    calls: list[dict] = []
    _patch_install(tmp_path, monkeypatch, _not_found(), calls)

    result = CliRunner().invoke(godot_install, ["9.9"])

    assert result.exit_code == 0
    assert "Version 9.9-stable not found" in result.output
    assert "godot list -r" in result.output
    assert len(calls) == 1


def test_reinstall_confirm_accept_replaces_old(tmp_path, monkeypatch) -> None:
    """已安装时确认 y: 删除旧目录后重装 (194 rmtree 分支)."""
    calls: list[dict] = []
    _patch_install(tmp_path, monkeypatch, None, calls)
    old_dir = tmp_path / "4.7-stable"
    old_dir.mkdir()
    (old_dir / "stale.bin").write_bytes(b"old")

    result = CliRunner().invoke(godot_install, ["4.7"], input="y\n")

    assert result.exit_code == 0, result.output
    assert not (old_dir / "stale.bin").exists()
    assert "Installed Godot 4.7-stable" in result.output


def test_install_embedded_csharp_sets_suffix(tmp_path, monkeypatch) -> None:
    """版本串内嵌 -csharp: 触发 csharp 分支并落到 -csharp 目录 (170)."""
    calls: list[dict] = []
    _patch_install(tmp_path, monkeypatch, None, calls)

    result = CliRunner().invoke(godot_install, ["4.7-csharp"])

    assert result.exit_code == 0, result.output
    assert "Installed Godot 4.7-stable-csharp" in result.output
    assert (tmp_path / "4.7-stable-csharp").exists()
    assert not (tmp_path / "4.7-stable").exists()


def test_install_extraction_failure_cleans_up(tmp_path, monkeypatch) -> None:
    """解压失败: 报错并清理版本目录与压缩包 (298-304)."""
    calls: list[dict] = []
    _patch_install(tmp_path, monkeypatch, None, calls, invalid_zip=True)

    result = CliRunner().invoke(godot_install, ["4.7"])

    assert result.exit_code == 0, result.output
    assert "Extraction failed" in result.output
    assert not (tmp_path / "4.7-stable").exists()
    assert list(tmp_path.glob("Godot_v*.zip")) == []


def test_install_extract_interrupt_cancels_cleanly(tmp_path, monkeypatch) -> None:
    """解压阶段 Ctrl+C: 清理目录与压缩包, 130 退出 (290-297)."""
    calls: list[dict] = []
    _patch_install(tmp_path, monkeypatch, None, calls)
    monkeypatch.setattr(
        "gdpm.cli.commands.godot.common.prepare_engine_dir",
        lambda d: (_ for _ in ()).throw(KeyboardInterrupt()),
    )

    result = CliRunner().invoke(godot_install, ["4.7"])

    assert result.exit_code == 130, result.output
    assert "Cancelled" in result.output
    assert not (tmp_path / "4.7-stable").exists()
    assert list(tmp_path.glob("Godot_v*.zip")) == []


def test_install_download_failure_after_write_cleans_zip(tmp_path, monkeypatch) -> None:
    """下载写出压缩包后再失败: 失败提示 + 压缩包被清理 (273)."""
    calls: list[dict] = []
    _patch_install(
        tmp_path,
        monkeypatch,
        RuntimeError("net down"),
        calls,
        error_after_write=True,
    )

    result = CliRunner().invoke(godot_install, ["4.7"])

    assert result.exit_code == 0, result.output
    assert "Download failed" in result.output
    assert list(tmp_path.glob("Godot_v*.zip")) == []


def test_install_progress_callback_drives_bar(tmp_path, monkeypatch) -> None:
    """下载进度回调真实驱动进度条 (228-231: 首回调设总量, 后续增量)."""
    calls: list[dict] = []
    _patch_install(tmp_path, monkeypatch, None, calls, fire_progress=True)

    result = CliRunner().invoke(godot_install, ["4.7"])

    assert result.exit_code == 0, result.output
    assert "Installed Godot 4.7-stable" in result.output
    assert calls
