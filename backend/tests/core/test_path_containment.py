"""目录逃逸判断只有一处实现：app/utils/common_util.resolve_within_root。"""

from pathlib import Path

from app.utils.common_util import resolve_within_root

BACKEND = Path(__file__).resolve().parents[2]

DELEGATING_FILES = [
    "app/api/v1/module_common/file/service.py",
    "app/utils/upload_util.py",
    "app/plugin/module_ai/knowledge/document_lifecycle.py",
    "app/plugin/module_ai/knowledge/_upload_recovery.py",
]


def test_relative_path_is_resolved_inside_root(tmp_path: Path) -> None:
    (tmp_path / "knowledge" / "a.docx").parent.mkdir(parents=True)
    (tmp_path / "knowledge" / "a.docx").write_bytes(b"x")
    assert resolve_within_root("knowledge/a.docx", tmp_path) == "knowledge/a.docx"
    assert resolve_within_root(tmp_path / "knowledge" / "a.docx", tmp_path) == "knowledge/a.docx"


def test_paths_outside_root_are_rejected(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "outside.txt").write_bytes(b"x")
    assert resolve_within_root("../outside.txt", root) is None
    assert resolve_within_root(tmp_path / "outside.txt", root) is None
    assert resolve_within_root("/etc/passwd", root) is None


def test_symlink_escape_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "outside.txt").write_bytes(b"x")
    (root / "link.txt").symlink_to(tmp_path / "outside.txt")
    assert resolve_within_root("link.txt", root) is None


def test_containment_check_is_not_reimplemented() -> None:
    offenders = [
        name
        for name in DELEGATING_FILES
        if "relative_to(" in (BACKEND / name).read_text(encoding="utf-8")
    ]
    assert offenders == [], f"请复用 resolve_within_root：{offenders}"
