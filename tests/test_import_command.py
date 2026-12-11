"""
gdpm import 命令测试.

覆盖来源判定 (目录/zip/非法)、Store 插件导入 (跳过/提示确认/-y 覆盖/
发布者推导与缺失/下载失败)、本地插件导入 (目录与 zip 来源/缺失/确认/
覆盖/标记与锁写入) 及配置锁更新; Store/Manager 用内存假实现.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

from click.testing import CliRunner

from gdpm.cli.commands.import_cmd import import_cmd
from gdpm.config.project import ProjectConfig, write_project_config
from gdpm.lockfile.lock import read_lockfile, write_lockfile
from gdpm.models.dependency import Dependency
from gdpm.models.lock import LockEntry


# pylint: disable-next=too-few-public-methods
class FakeStore:
    """Store 桩: 记录关闭."""

    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        """记录关闭状态."""
        self.closed = True


class FakeManager:
    """Manager 桩: 记录下载/安装, 类级开关注入下载失败."""

    download_error: Exception | None = None

    def __init__(self, addons_dir: Path, cache: object, store: object) -> None:
        del addons_dir, cache, store
        self.downloads: list[tuple[str, str, str]] = []
        self.installs: list[tuple[str, str]] = []

    async def download(
        self, publisher: str, name: str, version: str
    ) -> tuple[Path, str]:
        """记录下载请求并返回占位 zip 与版本."""
        self.downloads.append((publisher, name, version))
        if FakeManager.download_error:
            raise FakeManager.download_error
        zip_path = Path("/tmp") / f"fake-{name}.zip"
        return zip_path, version or "9.9.9"

    def install_from_zip(
        self, zip_path: Path, name: str, publisher: str
    ) -> dict[str, object]:
        """记录安装调用."""
        del zip_path
        self.installs.append((name, publisher))
        return {}


def _local_zip_bytes(name: str) -> bytes:
    """构造本地插件 zip 的字节内容."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{name}/plugin.cfg", "[plugin]")
    return buf.getvalue()


def _manifest(*plugins: dict[str, str]) -> dict:
    """构造 manifest.json 内容."""
    return {
        "version": 1,
        "exported_at": "2026-01-01T00:00:00+00:00",
        "project": {"name": "proj", "godot": ">=4.0"},
        "plugins": list(plugins),
    }


def _project(
    tmp_path: Path,
    *,
    deps: dict[str, Dependency] | None = None,
    lock_entries: list[LockEntry] | None = None,
) -> None:
    """写入 gdproject.toml 与锁文件."""
    config = ProjectConfig(name="proj", dependencies=deps or {})
    write_project_config(config, tmp_path / "gdproject.toml")
    if lock_entries is not None:
        write_lockfile(lock_entries, tmp_path / "gdpm.lock")


def _invoke(
    monkeypatch,
    tmp_path: Path,
    source: Path,
    *,
    yes: bool = False,
    input_text: str = "",
) -> tuple[object, FakeManager, FakeStore]:
    """打桩项目根/Store/Manager 后执行 import, 返回结果与桩."""
    store = FakeStore()
    manager = FakeManager(tmp_path / "addons", None, store)
    monkeypatch.setattr(
        "gdpm.cli.commands.import_cmd.require_project", lambda: tmp_path
    )
    monkeypatch.setattr("gdpm.cli.commands.import_cmd.StoreClient", lambda: store)
    monkeypatch.setattr(
        "gdpm.cli.commands.import_cmd.PluginManager",
        lambda addons_dir, cache, _store: manager,
    )
    monkeypatch.setattr(
        "gdpm.cli.commands.import_cmd.read_global_config",
        lambda: SimpleNamespace(cache_dir=str(tmp_path / "cache")),
    )
    args = [str(source)]
    if yes:
        args.append("-y")
    result = CliRunner().invoke(import_cmd, args, input=input_text)
    return result, manager, store


def _write_dir_source(tmp_path: Path, manifest: dict, zips: dict[str, bytes]) -> Path:
    """构造目录来源: manifest + 本地插件 zip 文件."""
    src = tmp_path / "backup"
    src.mkdir(exist_ok=True)
    (src / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    for name, data in zips.items():
        target = src / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return src


def _write_zip_source(tmp_path: Path, manifest: dict, zips: dict[str, bytes]) -> Path:
    """构造 zip 来源: manifest + 本地插件 zip 条目."""
    src = tmp_path / "backup.zip"
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        for name, data in zips.items():
            zf.writestr(name, data)
    return src


# ---------- 来源判定 ----------


def test_import_dir_without_manifest_exits(monkeypatch, tmp_path) -> None:
    """目录来源缺 manifest.json 时报错退出."""
    src = tmp_path / "backup"
    src.mkdir()
    _project(tmp_path)

    result, _, _ = _invoke(monkeypatch, tmp_path, src)

    assert result.exit_code == 1
    assert "No manifest.json found in directory" in result.output


def test_import_zip_without_manifest_exits(monkeypatch, tmp_path) -> None:
    """zip 来源缺 manifest.json 时报错退出."""
    src = tmp_path / "backup.zip"
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("other.txt", "x")
    _project(tmp_path)

    result, _, _ = _invoke(monkeypatch, tmp_path, src)

    assert result.exit_code == 1
    assert "No manifest.json found in zip" in result.output


def test_import_invalid_source_exits(monkeypatch, tmp_path) -> None:
    """既非目录也非合法 zip 时报错退出."""
    src = tmp_path / "notes.txt"
    src.write_text("plain text", encoding="utf-8")
    _project(tmp_path)

    result, _, _ = _invoke(monkeypatch, tmp_path, src)

    assert result.exit_code == 1
    assert "not a valid zip or directory" in result.output


# ---------- Store 插件 ----------


def test_import_store_plugin_from_dir(monkeypatch, tmp_path) -> None:
    """目录来源导入 Store 插件, 写入配置与锁."""
    manifest = _manifest(
        {
            "name": "alpha",
            "version": "v1.1.0",
            "source": "store+pub/alpha",
            "type": "store",
            "publisher": "pub",
        }
    )
    src = _write_dir_source(tmp_path, manifest, {})
    _project(tmp_path)

    result, manager, store = _invoke(monkeypatch, tmp_path, src)

    assert result.exit_code == 0, result.output
    assert "Importing 1 plugin(s)..." in result.output
    assert manager.downloads == [("pub", "alpha", "1.1.0")]
    assert manager.installs == [("alpha", "pub")]
    assert "Installed alpha 1.1.0" in result.output
    assert "Imported 1 plugin(s)" in result.output
    assert "Updated gdproject.toml" in result.output
    assert store.closed is True
    entries = {e.name: e for e in read_lockfile(tmp_path / "gdpm.lock")}
    assert entries["alpha"].version == "1.1.0"
    assert entries["alpha"].source == "store+pub/alpha"
    config_text = (tmp_path / "gdproject.toml").read_text(encoding="utf-8")
    assert "alpha" in config_text


def test_import_store_publisher_from_source(monkeypatch, tmp_path) -> None:
    """manifest 无 publisher 时从 source 推导."""
    manifest = _manifest(
        {
            "name": "alpha",
            "version": "v1.1.0",
            "source": "store+pubx/alpha",
            "type": "store",
        }
    )
    src = _write_dir_source(tmp_path, manifest, {})
    _project(tmp_path)

    result, manager, _ = _invoke(monkeypatch, tmp_path, src)

    assert result.exit_code == 0, result.output
    assert manager.downloads == [("pubx", "alpha", "1.1.0")]


def test_import_store_already_installed_skipped(monkeypatch, tmp_path) -> None:
    """锁版本一致时跳过已安装插件."""
    manifest = _manifest(
        {
            "name": "alpha",
            "version": "v1.0.0",
            "source": "store+pub/alpha",
            "type": "store",
            "publisher": "pub",
        }
    )
    src = _write_dir_source(tmp_path, manifest, {})
    _project(
        tmp_path,
        deps={"alpha": Dependency.from_spec("alpha", "^1.0.0", publisher_slug="pub")},
        lock_entries=[
            LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha")
        ],
    )

    result, manager, _ = _invoke(monkeypatch, tmp_path, src)

    assert result.exit_code == 0, result.output
    assert "already installed, skipped" in result.output
    assert manager.downloads == []
    assert "Imported" not in result.output


def test_import_store_prompt_declined(monkeypatch, tmp_path) -> None:
    """已安装但版本不同, 拒绝提示则跳过."""
    manifest = _manifest(
        {
            "name": "alpha",
            "version": "v2.0.0",
            "source": "store+pub/alpha",
            "type": "store",
            "publisher": "pub",
        }
    )
    src = _write_dir_source(tmp_path, manifest, {})
    _project(
        tmp_path,
        deps={"alpha": Dependency.from_spec("alpha", "^1.0.0", publisher_slug="pub")},
        lock_entries=[
            LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha")
        ],
    )

    result, manager, _ = _invoke(monkeypatch, tmp_path, src, input_text="n\n")

    assert "v1.0.0 → vv2.0.0" in result.output
    assert "alpha (skipped)" in result.output
    assert manager.downloads == []


def test_import_store_prompt_accepted(monkeypatch, tmp_path) -> None:
    """已安装且版本不同, 确认后更新."""
    manifest = _manifest(
        {
            "name": "alpha",
            "version": "v2.0.0",
            "source": "store+pub/alpha",
            "type": "store",
            "publisher": "pub",
        }
    )
    src = _write_dir_source(tmp_path, manifest, {})
    _project(
        tmp_path,
        deps={"alpha": Dependency.from_spec("alpha", "^1.0.0", publisher_slug="pub")},
        lock_entries=[
            LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha")
        ],
    )

    result, manager, _ = _invoke(monkeypatch, tmp_path, src, input_text="y\n")

    assert result.exit_code == 0, result.output
    assert manager.downloads == [("pub", "alpha", "2.0.0")]
    assert "Imported 1 plugin(s)" in result.output


def test_import_store_overwrite_with_yes(monkeypatch, tmp_path) -> None:
    """-y 跳过确认直接覆盖更新."""
    manifest = _manifest(
        {
            "name": "alpha",
            "version": "v2.0.0",
            "source": "store+pub/alpha",
            "type": "store",
            "publisher": "pub",
        }
    )
    src = _write_dir_source(tmp_path, manifest, {})
    _project(
        tmp_path,
        deps={"alpha": Dependency.from_spec("alpha", "^1.0.0", publisher_slug="pub")},
        lock_entries=[
            LockEntry(name="alpha", version="v1.0.0", source="store+pub/alpha")
        ],
    )

    result, manager, _ = _invoke(monkeypatch, tmp_path, src, yes=True)

    assert manager.downloads == [("pub", "alpha", "2.0.0")]
    assert "Imported 1 plugin(s)" in result.output
    assert "Installed alpha 2.0.0" in result.output


def test_import_store_publisher_unresolvable(monkeypatch, tmp_path) -> None:
    """publisher 与 source 均无法给出发布者时上报错误."""
    manifest = _manifest(
        {
            "name": "alpha",
            "version": "v1.1.0",
            "source": "",
            "type": "store",
        }
    )
    src = _write_dir_source(tmp_path, manifest, {})
    _project(tmp_path)

    result, manager, _ = _invoke(monkeypatch, tmp_path, src)

    assert "Cannot resolve publisher for 'alpha'" in result.output
    assert manager.downloads == []
    assert "Imported" not in result.output


def test_import_store_download_failure(monkeypatch, tmp_path) -> None:
    """下载失败计入 errors 且不写配置."""
    manifest = _manifest(
        {
            "name": "alpha",
            "version": "v1.1.0",
            "source": "store+pub/alpha",
            "type": "store",
            "publisher": "pub",
        }
    )
    src = _write_dir_source(tmp_path, manifest, {})
    _project(tmp_path)
    monkeypatch.setattr(FakeManager, "download_error", RuntimeError("boom"))

    result, _, _ = _invoke(monkeypatch, tmp_path, src)

    assert "Failed to install alpha: boom" in result.output
    assert "Imported" not in result.output
    assert not (tmp_path / "gdpm.lock").exists()


# ---------- 本地插件 ----------


def test_import_local_from_dir(monkeypatch, tmp_path) -> None:
    """目录来源导入本地插件: 复制 zip、解压、打标记并写锁."""
    manifest = _manifest(
        {
            "name": "gamma",
            "version": "local",
            "source": "local",
            "type": "local",
            "file": "local-plugins/gamma.zip",
        }
    )
    src = _write_dir_source(
        tmp_path,
        manifest,
        {"local-plugins/gamma.zip": _local_zip_bytes("gamma")},
    )
    _project(tmp_path)

    result, manager, _ = _invoke(monkeypatch, tmp_path, src)

    assert result.exit_code == 0, result.output
    assert manager.downloads == []
    assert "Installed gamma (local)" in result.output
    assert "Imported 1 plugin(s)" in result.output
    assert (tmp_path / "gdpm-local" / "gamma.zip").exists()
    tag = tmp_path / "addons" / "gamma" / "tag.gdpm"
    assert tag.read_text(encoding="utf-8") == "local+gamma"
    entries = {e.name: e for e in read_lockfile(tmp_path / "gdpm.lock")}
    assert entries["gamma"].version == "local"
    config_text = (tmp_path / "gdproject.toml").read_text(encoding="utf-8")
    assert "local = true" in config_text


def test_import_local_from_zip(monkeypatch, tmp_path) -> None:
    """zip 来源导入本地插件: 从归档条目释放."""
    manifest = _manifest(
        {
            "name": "gamma",
            "version": "local",
            "source": "local",
            "type": "local",
            "file": "local-plugins/gamma.zip",
        }
    )
    src = _write_zip_source(
        tmp_path, manifest, {"local-plugins/gamma.zip": _local_zip_bytes("gamma")}
    )
    _project(tmp_path)

    result, _, _ = _invoke(monkeypatch, tmp_path, src)

    assert result.exit_code == 0, result.output
    assert (tmp_path / "gdpm-local" / "gamma.zip").exists()
    assert (tmp_path / "addons" / "gamma" / "tag.gdpm").exists()
    assert "Imported 1 plugin(s)" in result.output


def test_import_local_missing_zip_in_dir(monkeypatch, tmp_path) -> None:
    """目录来源缺本地 zip 时上报错误."""
    manifest = _manifest(
        {
            "name": "gamma",
            "version": "local",
            "source": "local",
            "type": "local",
            "file": "local-plugins/gamma.zip",
        }
    )
    src = _write_dir_source(tmp_path, manifest, {})
    _project(tmp_path)

    result, _, _ = _invoke(monkeypatch, tmp_path, src)

    assert "Local plugin zip not found: local-plugins/gamma.zip" in result.output
    assert "Imported" not in result.output


def test_import_local_missing_zip_in_archive(monkeypatch, tmp_path) -> None:
    """zip 来源缺本地 zip 条目时上报错误."""
    manifest = _manifest(
        {
            "name": "gamma",
            "version": "local",
            "source": "local",
            "type": "local",
            "file": "local-plugins/gamma.zip",
        }
    )
    src = _write_zip_source(tmp_path, manifest, {})
    _project(tmp_path)

    result, _, _ = _invoke(monkeypatch, tmp_path, src)

    assert "Local plugin zip not found in archive: local-plugins/gamma.zip" in (
        result.output
    )
    assert "Imported" not in result.output


def test_import_local_prompt_declined(monkeypatch, tmp_path) -> None:
    """本地插件已安装, 拒绝提示则跳过."""
    manifest = _manifest(
        {
            "name": "gamma",
            "version": "local",
            "source": "local",
            "type": "local",
            "file": "gamma.zip",
        }
    )
    src = _write_dir_source(
        tmp_path, manifest, {"gamma.zip": _local_zip_bytes("gamma")}
    )
    _project(
        tmp_path,
        deps={"gamma": Dependency.from_spec("gamma", "*", is_local=True)},
    )

    result, _, _ = _invoke(monkeypatch, tmp_path, src, input_text="n\n")

    assert "gamma already installed. Overwrite?" in result.output
    assert "gamma (skipped)" in result.output
    assert "Imported" not in result.output


def test_import_local_prompt_accepted(monkeypatch, tmp_path) -> None:
    """本地插件已安装, 确认后覆盖."""
    manifest = _manifest(
        {
            "name": "gamma",
            "version": "local",
            "source": "local",
            "type": "local",
            "file": "gamma.zip",
        }
    )
    src = _write_dir_source(
        tmp_path, manifest, {"gamma.zip": _local_zip_bytes("gamma")}
    )
    _project(
        tmp_path,
        deps={"gamma": Dependency.from_spec("gamma", "*", is_local=True)},
    )
    existing = tmp_path / "addons" / "gamma"
    existing.mkdir(parents=True)
    (existing / "old.txt").write_text("stale", encoding="utf-8")

    result, _, _ = _invoke(monkeypatch, tmp_path, src, input_text="y\n")

    assert result.exit_code == 0, result.output
    assert "Imported 1 plugin(s)" in result.output
    assert not (existing / "old.txt").exists()
    assert (existing / "tag.gdpm").exists()


def test_import_local_overwrite_with_yes(monkeypatch, tmp_path) -> None:
    """-y 跳过确认直接覆盖本地插件."""
    manifest = _manifest(
        {
            "name": "gamma",
            "version": "local",
            "source": "local",
            "type": "local",
            "file": "gamma.zip",
        }
    )
    src = _write_dir_source(
        tmp_path, manifest, {"gamma.zip": _local_zip_bytes("gamma")}
    )
    _project(
        tmp_path,
        deps={"gamma": Dependency.from_spec("gamma", "*", is_local=True)},
    )
    existing = tmp_path / "addons" / "gamma"
    existing.mkdir(parents=True)
    (existing / "old.txt").write_text("stale", encoding="utf-8")

    result, _, _ = _invoke(monkeypatch, tmp_path, src, yes=True)

    assert "gamma already installed, overwriting..." in result.output
    assert "Imported 1 plugin(s)" in result.output
    assert not (existing / "old.txt").exists()
