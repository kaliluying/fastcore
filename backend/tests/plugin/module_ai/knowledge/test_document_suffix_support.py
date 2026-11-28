"""知识库可用文档格式只有一处声明（app/plugin/module_ai/knowledge/extractors.py）。"""

import json
from pathlib import Path

import pytest

from app.plugin.module_ai.knowledge.extractors import (
    DOCUMENT_SUFFIXES,
    SUPPORTED_DOCUMENT_SUFFIXES,
    is_supported_document,
)

BACKEND = Path(__file__).resolve().parents[4]
EXTRACTORS = BACKEND / "app/plugin/module_ai/knowledge/extractors.py"


@pytest.mark.parametrize("filename", ["a.txt", "a.md", "a.pdf", "a.docx", "A.PDF"])
def test_supported_document_accepts_lowercased_suffix(filename: str) -> None:
    assert is_supported_document(filename)


@pytest.mark.parametrize("filename", [None, "", "a.doc", "a.xlsx", "a", "a.pdf.exe"])
def test_supported_document_rejects_other_formats(filename: str | None) -> None:
    assert not is_supported_document(filename)


def test_suffix_set_is_declared_once() -> None:
    offenders = []
    assert EXTRACTORS.is_file()
    for path in EXTRACTORS.parent.parent.rglob("*.py"):
        if path == EXTRACTORS:
            continue
        source = path.read_text(encoding="utf-8")
        if all(f'"{suffix}"' in source for suffix in (".txt", ".pdf", ".docx")):
            offenders.append(str(path.relative_to(BACKEND)))
    assert offenders == [], f"请复用 SUPPORTED_DOCUMENT_SUFFIXES：{offenders}"
    assert SUPPORTED_DOCUMENT_SUFFIXES == frozenset({".txt", ".md", ".pdf", ".docx"})


def test_browser_document_formats_match_the_extractor_contract() -> None:
    frontend = BACKEND.parent / "frontend"
    if not frontend.is_dir():
        pytest.skip("后端独立 checkout 无浏览器产物")
    projection = frontend / "src/views/module_ai/documentFormats.json"
    assert json.loads(projection.read_text(encoding="utf-8")) == list(DOCUMENT_SUFFIXES)
