"""私有存储目录只能有 settings 一个来源，防止 path_conf 再长出并行定义。"""

from pathlib import Path

from app.config import path_conf

APP_DIR = Path(__file__).resolve().parents[2] / "app"


def test_path_conf_keeps_only_non_configurable_infra_paths() -> None:
    for name in ("UPLOAD_DIR", "DOWNLOAD_DIR", "STATIC_DIR"):
        assert not hasattr(path_conf, name), f"{name} 由 settings 提供，不应在 path_conf 重复定义"


def test_upload_root_literal_is_defined_once() -> None:
    owners = [
        path.relative_to(APP_DIR).as_posix()
        for path in APP_DIR.rglob("*.py")
        if '"storage" / "upload"' in path.read_text(encoding="utf-8")
    ]
    assert owners == ["config/setting.py"]
