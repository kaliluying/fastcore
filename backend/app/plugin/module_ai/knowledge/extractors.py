import shutil
import subprocess
import tempfile
from pathlib import Path

import anyio
from docx import Document
from docx.table import Table
from pypdf import PdfReader


class DocumentExtractionError(ValueError):
    """可安全展示给用户、并支持其采取措施的文档解析错误。"""


# 知识库可解析的文档格式；上传校验与附件解析共用这一处声明。
DOCUMENT_SUFFIXES = (".txt", ".md", ".pdf", ".docx")
SUPPORTED_DOCUMENT_SUFFIXES = frozenset(DOCUMENT_SUFFIXES)
DOCUMENT_FORMAT_LABEL = "、".join(suffix[1:].upper() for suffix in DOCUMENT_SUFFIXES)


def is_supported_document(filename: str | None) -> bool:
    """判断文件是否属于知识库可解析的文档格式。"""
    return Path(filename or "").suffix.lower() in SUPPORTED_DOCUMENT_SUFFIXES


def _ocr_pdf_page(path: Path, page_number: int) -> str:
    renderer, recognizer = shutil.which("pdftoppm"), shutil.which("tesseract")
    if not renderer or not recognizer:
        raise DocumentExtractionError(
            "扫描 PDF 需要 OCR：请管理员安装 Poppler（pdftoppm）和 Tesseract 及中文/英文语言包后重新索引。"
        )
    try:
        languages = subprocess.run(
            [recognizer, "--list-langs"], check=True, capture_output=True, text=True, timeout=10
        ).stdout.splitlines()
        selected = [language for language in ("chi_sim", "eng") if language in languages]
        if not selected:
            raise DocumentExtractionError("OCR 缺少中文或英文语言包，请管理员安装 chi_sim 或 eng 后重新索引。")
        with tempfile.TemporaryDirectory(prefix="knowledge-ocr-") as directory:
            image = Path(directory) / "page"
            subprocess.run(
                [
                    renderer,
                    "-f",
                    str(page_number),
                    "-l",
                    str(page_number),
                    "-singlefile",
                    "-scale-to",
                    "2400",
                    "-png",
                    str(path),
                    str(image),
                ],
                check=True,
                capture_output=True,
                timeout=60,
            )
            result = subprocess.run(
                [recognizer, str(image.with_suffix(".png")), "stdout", "-l", "+".join(selected)],
                check=True,
                capture_output=True,
                text=True,
                timeout=60,
            )
            return result.stdout.strip()
    except (subprocess.SubprocessError, OSError):
        raise DocumentExtractionError(
            "扫描 PDF 文字识别失败或超时，请检查 OCR 工具与文件，或拆分文档后重新上传。"
        ) from None


def _decode_text_bytes(raw: bytes) -> str:
    """按 UTF-8（含 BOM）-> GB18030 -> UTF-8 替换解码，避免中文旧编码静默丢字。"""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _format_docx_cell_text(text: str) -> str:
    """规范化 Markdown 表格单元格文本，转义竖线并将换行折为 <br>。"""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    joined = "<br>".join(lines)
    return joined.replace("|", "\\|")


def _format_docx_table_markdown(table: Table) -> str:
    """将 docx 表格转为保留表头/行结构的 Markdown 表格文本。"""
    rows: list[list[str]] = []
    for row in table.rows:
        # 合并单元格可能在行的单元格序列中重复出现。
        seen = set()
        cells = []
        for cell in row.cells:
            if cell._tc not in seen:
                seen.add(cell._tc)
                cells.append(_format_docx_cell_text(cell.text))
        if any(cells):
            rows.append(cells)
    if not rows:
        return ""
    col_count = max(len(r) for r in rows)
    normalized = [r + [""] * (col_count - len(r)) for r in rows]
    header = "| " + " | ".join(normalized[0]) + " |"
    separator = "| " + " | ".join(["---"] * col_count) + " |"
    body = ["| " + " | ".join(r) + " |" for r in normalized[1:]]
    return "\n".join([header, separator, *body])


def _extract_text_sync(path: str | Path) -> str:
    file_path = Path(path)
    suffix = file_path.suffix.lower()
    if suffix in {".txt", ".md"}:
        return _decode_text_bytes(file_path.read_bytes())
    if suffix == ".pdf":
        reader = PdfReader(str(file_path))
        if len(reader.pages) > 500:
            raise DocumentExtractionError("PDF 超过 500 页，请拆分文档后重新上传。")
        texts = []
        ocr_pages = 0
        for number, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ""
            # 无图像的空页保持为空；扫描页必须执行实际 OCR。
            if not text.strip() and len(page.images):
                ocr_pages += 1
                if ocr_pages > 50:
                    raise DocumentExtractionError("扫描 PDF 超过 50 页，请拆分文档后重新上传。")
                text = _ocr_pdf_page(file_path, number)
                if not text:
                    raise DocumentExtractionError(f"扫描 PDF 第 {number} 页未识别到文字，请检查扫描清晰度后重新上传。")
            texts.append(text)
        return "\n".join(texts)
    if suffix == ".docx":
        document = Document(str(file_path))
        texts = []
        for block in document.iter_inner_content():
            if isinstance(block, Table):
                table_md = _format_docx_table_markdown(block)
                if table_md:
                    texts.append(table_md)
            else:
                texts.append(block.text)
        return "\n".join(texts)
    raise ValueError(f"unsupported knowledge document type: {suffix}")


async def extract_text(path: str | Path) -> str:
    return await anyio.to_thread.run_sync(_extract_text_sync, path)
