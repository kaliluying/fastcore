"""沿文本边界与文档结构拆分提取后的文档。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

_BOUNDARIES = ("\n\n", "\n", "。", "！", "？", ". ", "! ", "? ", "；", "; ", " ")
_SEMANTIC_BOUNDARIES = ("\n\n", "\n", "。", "！", "？", "；", ". ", "! ", "? ", "; ", ".", "!", "?", ";", " ")

_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_ATX_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_TABLE_SEP_RE = re.compile(r"^\|?[\s:]*-{1,}[\s:]*(\|[\s:]*-{1,}[\s:]*)+\|?$|^\|[\s:]*-{1,}[\s:]*\|$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_WHITESPACE_RE = re.compile(r"\s+")

_SHORT_TAIL_RATIO = 0.15
_SHORT_TAIL_MIN_CHARS = 32
_MERGE_TOLERANCE_RATIO = 1.15
CHUNKER_SCHEMA_VERSION = "v1"


def derive_chunker_version(
    *,
    chunk_size: int | None = None,
    overlap: int | None = None,
    structure_aware: bool | None = None,
    contextual_prefix: bool | None = None,
    max_prefix_chars: int | None = None,
    parent_child_enabled: bool | None = None,
    parent_chunk_size: int | None = None,
    parent_chunk_overlap: int | None = None,
    child_chunk_size: int | None = None,
    child_chunk_overlap: int | None = None,
) -> str:
    """根据当前切块策略与参数派生稳定的短版本标识（不超过 64 字符）。"""
    if (
        chunk_size is None
        or overlap is None
        or structure_aware is None
        or contextual_prefix is None
        or max_prefix_chars is None
        or parent_child_enabled is None
    ):
        from app.plugin.module_ai.config import settings

        chunk_size = settings.CHUNK_SIZE if chunk_size is None else chunk_size
        overlap = settings.CHUNK_OVERLAP if overlap is None else overlap
        structure_aware = settings.CHUNK_STRUCTURE_AWARE if structure_aware is None else structure_aware
        contextual_prefix = settings.CHUNK_CONTEXTUAL_PREFIX if contextual_prefix is None else contextual_prefix
        max_prefix_chars = (
            settings.CHUNK_CONTEXTUAL_PREFIX_MAX_CHARS if max_prefix_chars is None else max_prefix_chars
        )
        parent_child_enabled = (
            settings.PARENT_CHILD_ENABLED if parent_child_enabled is None else parent_child_enabled
        )
        if parent_child_enabled:
            parent_chunk_size = settings.PARENT_CHUNK_SIZE if parent_chunk_size is None else parent_chunk_size
            parent_chunk_overlap = (
                settings.PARENT_CHUNK_OVERLAP if parent_chunk_overlap is None else parent_chunk_overlap
            )
            child_chunk_size = settings.CHILD_CHUNK_SIZE if child_chunk_size is None else child_chunk_size
            child_chunk_overlap = (
                settings.CHILD_CHUNK_OVERLAP if child_chunk_overlap is None else child_chunk_overlap
            )
    elif parent_child_enabled and (
        parent_chunk_size is None
        or parent_chunk_overlap is None
        or child_chunk_size is None
        or child_chunk_overlap is None
    ):
        from app.plugin.module_ai.config import settings

        parent_chunk_size = settings.PARENT_CHUNK_SIZE if parent_chunk_size is None else parent_chunk_size
        parent_chunk_overlap = (
            settings.PARENT_CHUNK_OVERLAP if parent_chunk_overlap is None else parent_chunk_overlap
        )
        child_chunk_size = settings.CHILD_CHUNK_SIZE if child_chunk_size is None else child_chunk_size
        child_chunk_overlap = settings.CHILD_CHUNK_OVERLAP if child_chunk_overlap is None else child_chunk_overlap

    mode = "struct" if structure_aware else "legacy"
    if parent_child_enabled:
        ctx_part = f"ctx1-p{max_prefix_chars}" if contextual_prefix else "ctx0"
        return (
            f"pc1-{mode}-{CHUNKER_SCHEMA_VERSION}"
            f"-ps{parent_chunk_size}-po{parent_chunk_overlap}"
            f"-cc{child_chunk_size}-co{child_chunk_overlap}"
            f"-{ctx_part}"
        )[:64]
    if contextual_prefix:
        return f"{mode}-{CHUNKER_SCHEMA_VERSION}-cs{chunk_size}-ov{overlap}-ctx1-p{max_prefix_chars}"[:64]
    return f"{mode}-{CHUNKER_SCHEMA_VERSION}-cs{chunk_size}-ov{overlap}-ctx0"[:64]


@dataclass(frozen=True, slots=True)
class StructuredChunk:
    """结构感知切块输出，保留当前所属标题路径。"""

    content: str
    section_path: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ParentChunkPiece:
    """Parent-Child 父分块输出，携带顺序索引与标题路径。"""

    parent_index: int
    content: str
    section_path: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ChildChunkPiece:
    """Parent-Child 子分块输出，关联所属父分块索引与标题路径。"""

    parent_index: int
    chunk_index: int
    content: str
    section_path: tuple[str, ...] = ()


@dataclass(slots=True)
class _Block:
    kind: Literal["heading", "code", "table", "text"]
    content: str
    section_path: tuple[str, ...]
    heading_level: int = 0


def _validate_split_args(chunk_size: int, overlap: int) -> None:
    if chunk_size <= 0 or not 0 <= overlap < chunk_size:
        raise ValueError("chunk_size must be positive and overlap must be between 0 and chunk_size")


def _split_text_legacy(text: str, *, chunk_size: int = 1000, overlap: int = 150) -> list[str]:
    """原有纯字符滑窗切块逻辑，用于向后兼容与评测对比回退。"""
    text = text.strip()
    if not text:
        return []

    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        if end < len(text):
            minimum = start + max(chunk_size // 2, overlap + 1)
            for boundary in _BOUNDARIES:
                position = text.rfind(boundary, minimum, end)
                if position >= 0:
                    end = position + len(boundary)
                    break
        chunks.append(text[start:end])
        if end == len(text):
            break
        start = max(start + 1, end - overlap)
    return chunks


def _is_fence_open(line: str) -> tuple[str, int] | None:
    match = _FENCE_OPEN_RE.match(line)
    if not match:
        return None
    fence, info = match.group(1), match.group(2)
    # CommonMark 规则：反引号围栏的 info string 不能包含反引号。
    if fence[0] == "`" and "`" in info:
        return None
    return fence[0], len(fence)


def _is_fence_close(line: str, fence_char: str, fence_len: int) -> bool:
    stripped = line.lstrip(" ")
    if len(line) - len(stripped) > 3:
        return False
    stripped = stripped.rstrip()
    return len(stripped) >= fence_len and all(ch == fence_char for ch in stripped)


def _split_table_cells(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_table_header_row(line: str, separator_line: str | None = None) -> bool:
    stripped = line.strip()
    if not stripped or "|" not in stripped:
        return False
    if separator_line is not None and _is_table_separator_row(separator_line):
        header_cells = _split_table_cells(stripped)
        sep_cells = _split_table_cells(separator_line)
        return bool(header_cells) and len(header_cells) == len(sep_cells)
    # 无分隔行上下文时维持更严格判断，避免误伤正文里的单个 '|'。
    return stripped.count("|") >= 2 or (stripped.startswith("|") and stripped.endswith("|"))


def _is_table_separator_row(line: str) -> bool:
    stripped = line.strip()
    if not stripped or "|" not in stripped or "-" not in stripped:
        return False
    return bool(_TABLE_SEP_RE.match(stripped))


def _parse_blocks(text: str) -> list[_Block]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    total = len(lines)
    blocks: list[_Block] = []
    section_stack: list[tuple[int, str]] = []
    i = 0

    def current_path() -> tuple[str, ...]:
        return tuple(title for _, title in section_stack)

    while i < total:
        line = lines[i]

        # 1. 空行直接跳过
        if not line.strip():
            i += 1
            continue

        # 2. 围栏代码块（优先识别，忽略其中的 '#' 注释）
        fence = _is_fence_open(line)
        if fence is not None:
            fence_char, fence_len = fence
            code_lines = [line]
            i += 1
            while i < total:
                code_lines.append(lines[i])
                if _is_fence_close(lines[i], fence_char, fence_len):
                    i += 1
                    break
                i += 1
            blocks.append(_Block(kind="code", content="\n".join(code_lines), section_path=current_path()))
            continue

        # 3. ATX 标题（空标题如单独的 "#" / "##" 不生成 heading 块）
        heading_match = _ATX_HEADING_RE.match(line)
        if heading_match is not None:
            level = len(heading_match.group(1))
            title = (heading_match.group(2) or "").strip()
            if title:
                while section_stack and section_stack[-1][0] >= level:
                    section_stack.pop()
                section_stack.append((level, title))
                blocks.append(
                    _Block(
                        kind="heading",
                        content=line.strip(),
                        section_path=current_path(),
                        heading_level=level,
                    )
                )
            i += 1
            continue

        # 4. Markdown 表格（表头行 + 分隔行 + 数据行，支持无外框 2 列 GFM 管道表）
        if i + 1 < total and _is_table_separator_row(lines[i + 1]) and _is_table_header_row(line, lines[i + 1]):
            table_lines = [line, lines[i + 1]]
            i += 2
            while i < total:
                row = lines[i]
                if not row.strip() or "|" not in row:
                    break
                if _is_fence_open(row) is not None or _ATX_HEADING_RE.match(row) is not None:
                    break
                table_lines.append(row)
                i += 1
            blocks.append(_Block(kind="table", content="\n".join(table_lines), section_path=current_path()))
            continue

        # 5. 普通文本段落（遇到空行保持段落分隔，遇到结构块立即停止）
        text_lines = [line]
        i += 1
        while i < total:
            nxt = lines[i]
            if _is_fence_open(nxt) is not None or _ATX_HEADING_RE.match(nxt) is not None:
                break
            if i + 1 < total and _is_table_separator_row(lines[i + 1]) and _is_table_header_row(nxt, lines[i + 1]):
                break
            text_lines.append(nxt)
            i += 1
        paragraph = "\n".join(text_lines).strip()
        if paragraph:
            blocks.append(_Block(kind="text", content=paragraph, section_path=current_path()))

    return blocks


def _split_plain_text(text: str, *, chunk_size: int, overlap: int) -> list[str]:
    """按段落 -> 换行 -> 中英文句界 -> 空格 -> 滑窗优先级切分普通文本。"""
    text = text.strip()
    if not text:
        return []
    if len(text) <= chunk_size:
        return [text]

    chunks: list[str] = []
    start = 0
    length = len(text)
    while start < length:
        while start < length and text[start].isspace():
            start += 1
        if start >= length:
            break

        end = min(start + chunk_size, length)
        if end < length:
            minimum = start + max(chunk_size // 2, overlap + 1)
            if minimum >= end:
                minimum = start + 1
            for boundary in _SEMANTIC_BOUNDARIES:
                position = text.rfind(boundary, minimum, end)
                if position >= 0:
                    candidate = position + len(boundary)
                    if candidate > start:
                        end = candidate
                        break

        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)

        if end >= length:
            break

        next_start = end - overlap
        if next_start <= start:
            next_start = start + 1
        start = next_start
    return chunks


def _split_code_block(content: str, *, chunk_size: int) -> list[str]:
    """保护完整代码块；超长时按行切分并在每段补齐围栏。"""
    if len(content) <= chunk_size:
        return [content]

    lines = content.split("\n")
    open_line = lines[0]
    fence = _is_fence_open(open_line)
    if fence is None:
        return _split_plain_text(content, chunk_size=chunk_size, overlap=0)

    fence_char, fence_len = fence
    has_close = len(lines) >= 2 and _is_fence_close(lines[-1], fence_char, fence_len)
    close_line = lines[-1] if has_close else fence_char * fence_len
    body_lines = lines[1:-1] if has_close else lines[1:]

    wrapper_len = len(open_line) + len(close_line) + 2  # open + "\n" + ... + "\n" + close
    budget = chunk_size - wrapper_len
    if budget < 20 or not body_lines:
        return _split_plain_text(content, chunk_size=chunk_size, overlap=0)

    pieces: list[str] = []
    current_lines: list[str] = []
    current_len = 0

    def flush() -> None:
        nonlocal current_lines, current_len
        if current_lines:
            body = "\n".join(current_lines)
            pieces.append(f"{open_line}\n{body}\n{close_line}")
            current_lines = []
            current_len = 0

    for raw_line in body_lines:
        if len(raw_line) > budget:
            flush()
            for offset in range(0, len(raw_line), budget):
                segment = raw_line[offset : offset + budget]
                pieces.append(f"{open_line}\n{segment}\n{close_line}")
            continue

        added_len = len(raw_line) if not current_lines else len(raw_line) + 1
        if current_lines and current_len + added_len > budget:
            flush()
        current_lines.append(raw_line)
        current_len += len(raw_line) if len(current_lines) == 1 else len(raw_line) + 1

    flush()
    return pieces or [content]


def _split_table_block(content: str, *, chunk_size: int) -> list[str]:
    """保护完整表格；超长时按行切分并在续块重复表头与分隔行。"""
    if len(content) <= chunk_size:
        return [content]

    lines = content.split("\n")
    if len(lines) < 2:
        return _split_plain_text(content, chunk_size=chunk_size, overlap=0)

    header_prefix = f"{lines[0]}\n{lines[1]}"
    rows = lines[2:]
    if not rows or len(header_prefix) + 2 >= chunk_size:
        # 表头+分隔行本身超长时退回安全切分，避免死循环。
        return _split_plain_text(content, chunk_size=chunk_size, overlap=0)

    row_budget = chunk_size - len(header_prefix) - 1
    pieces: list[str] = []
    current_rows: list[str] = []
    current_len = len(header_prefix)

    def flush() -> None:
        nonlocal current_rows, current_len
        if current_rows:
            pieces.append(header_prefix + "\n" + "\n".join(current_rows))
            current_rows = []
            current_len = len(header_prefix)

    for row in rows:
        if len(row) > row_budget:
            flush()
            for offset in range(0, len(row), max(1, row_budget)):
                pieces.append(header_prefix + "\n" + row[offset : offset + max(1, row_budget)])
            continue

        if current_rows and current_len + 1 + len(row) > chunk_size:
            flush()
        current_rows.append(row)
        current_len += 1 + len(row)

    flush()
    return pieces or [content]


def _merge_short_tail_chunks(
    chunks: list[tuple[StructuredChunk, bool]],
    *,
    chunk_size: int,
) -> list[StructuredChunk]:
    """在合理容差内合并同章节且无 overlap 的极短尾块，减少碎片并避免重复正文。"""
    if len(chunks) <= 1:
        return [item[0] for item in chunks]

    short_threshold = max(_SHORT_TAIL_MIN_CHARS, int(chunk_size * _SHORT_TAIL_RATIO))
    max_merged_len = int(chunk_size * _MERGE_TOLERANCE_RATIO)
    merged: list[StructuredChunk] = [chunks[0][0]]

    for chunk, has_overlap in chunks[1:]:
        prev = merged[-1]
        if (
            not has_overlap
            and chunk.section_path == prev.section_path
            and len(chunk.content) <= short_threshold
            and len(prev.content) + 2 + len(chunk.content) <= max_merged_len
        ):
            merged[-1] = StructuredChunk(
                content=f"{prev.content}\n\n{chunk.content}",
                section_path=prev.section_path,
            )
        else:
            merged.append(chunk)
    return merged


def split_text_structured(
    text: str,
    *,
    chunk_size: int = 1000,
    overlap: int = 150,
    structure_aware: bool = True,
) -> list[StructuredChunk]:
    """切分文档并返回携带标题层级路径的结构化分块列表。"""
    _validate_split_args(chunk_size, overlap)

    stripped = text.strip()
    if not stripped:
        return []

    if not structure_aware:
        return [
            StructuredChunk(content=chunk, section_path=())
            for chunk in _split_text_legacy(stripped, chunk_size=chunk_size, overlap=overlap)
            if chunk.strip()
        ]

    blocks = _parse_blocks(stripped)
    if not blocks:
        return []

    results: list[tuple[StructuredChunk, bool]] = []
    buffer_text = ""
    buffer_section: tuple[str, ...] = ()
    buffer_has_overlap = False
    pending_heading: str | None = None
    pending_heading_section: tuple[str, ...] = ()

    def flush_buffer() -> None:
        nonlocal buffer_text, buffer_section, buffer_has_overlap
        cleaned = buffer_text.strip()
        if cleaned:
            results.append((StructuredChunk(content=cleaned, section_path=buffer_section), buffer_has_overlap))
        buffer_text = ""
        buffer_section = ()
        buffer_has_overlap = False

    def emit_piece(piece: str, section: tuple[str, ...], *, has_overlap: bool = False) -> None:
        nonlocal buffer_text, buffer_section, buffer_has_overlap
        cleaned = piece.strip()
        if not cleaned:
            return
        if not buffer_text:
            buffer_text = cleaned
            buffer_section = section
            buffer_has_overlap = has_overlap
            return
        if not has_overlap and buffer_section == section and len(buffer_text) + 2 + len(cleaned) <= chunk_size:
            buffer_text = f"{buffer_text}\n\n{cleaned}"
            return
        flush_buffer()
        buffer_text = cleaned
        buffer_section = section
        buffer_has_overlap = has_overlap

    def attach_pending_heading(piece: str, section: tuple[str, ...]) -> str:
        nonlocal pending_heading, pending_heading_section
        if pending_heading is None:
            return piece
        heading = pending_heading
        heading_sec = pending_heading_section
        pending_heading = None
        pending_heading_section = ()
        if heading_sec == section and len(heading) + 2 + len(piece) <= chunk_size:
            return f"{heading}\n\n{piece}"
        emit_piece(heading, heading_sec)
        return piece

    for block in blocks:
        if block.kind == "heading":
            flush_buffer()
            if pending_heading is not None:
                # 连续标题：如果能合并在同节前或先落盘，避免丢失上级标题文字。
                emit_piece(pending_heading, pending_heading_section)
                flush_buffer()
            pending_heading = block.content
            pending_heading_section = block.section_path
            continue

        pieces_with_overlap = False
        if block.kind == "code":
            pieces = _split_code_block(block.content, chunk_size=chunk_size)
        elif block.kind == "table":
            pieces = _split_table_block(block.content, chunk_size=chunk_size)
        else:
            candidate = block.content
            if pending_heading is not None and pending_heading_section == block.section_path:
                combined = f"{pending_heading}\n\n{candidate}"
                if len(combined) <= chunk_size:
                    pending_heading = None
                    pending_heading_section = ()
                    emit_piece(combined, block.section_path)
                    continue
                pieces = _split_plain_text(combined, chunk_size=chunk_size, overlap=overlap)
                pending_heading = None
                pending_heading_section = ()
            else:
                pieces = _split_plain_text(candidate, chunk_size=chunk_size, overlap=overlap)
            pieces_with_overlap = overlap > 0 and len(pieces) > 1

        for index, piece in enumerate(pieces):
            if index == 0 and pending_heading is not None:
                piece = attach_pending_heading(piece, block.section_path)
            emit_piece(piece, block.section_path, has_overlap=pieces_with_overlap and index > 0)

    if pending_heading is not None:
        emit_piece(pending_heading, pending_heading_section)
    flush_buffer()

    return _merge_short_tail_chunks(results, chunk_size=chunk_size)


def split_text(
    text: str,
    *,
    chunk_size: int = 1000,
    overlap: int = 150,
    structure_aware: bool = False,
) -> list[str]:
    """切分文档正文。

    默认保持原有纯字符滑窗语义（structure_aware=False）以确保向后兼容；
    传入 structure_aware=True 时启用 Markdown 结构感知切块。
    """
    _validate_split_args(chunk_size, overlap)
    if not structure_aware:
        return _split_text_legacy(text, chunk_size=chunk_size, overlap=overlap)
    return [
        chunk.content
        for chunk in split_text_structured(text, chunk_size=chunk_size, overlap=overlap, structure_aware=True)
    ]


def _merge_section_paths(parent_path: tuple[str, ...], child_path: tuple[str, ...]) -> tuple[str, ...]:
    """合并父子标题路径并避免连续或前缀重复。"""
    if not child_path:
        return parent_path
    if not parent_path:
        return child_path
    if len(child_path) >= len(parent_path) and child_path[: len(parent_path)] == parent_path:
        return child_path
    merged: list[str] = list(parent_path)
    for item in child_path:
        if merged and merged[-1].lower() == item.lower():
            continue
        if item in merged:
            continue
        merged.append(item)
    return tuple(merged)


def split_text_parent_child(
    text: str,
    *,
    parent_chunk_size: int = 2000,
    parent_overlap: int = 200,
    child_chunk_size: int = 400,
    child_overlap: int = 80,
    structure_aware: bool = True,
) -> tuple[list[ParentChunkPiece], list[ChildChunkPiece]]:
    """按 Parent-Child 两级策略切分文档，保留父子结构与标题层级路径。"""
    _validate_split_args(parent_chunk_size, parent_overlap)
    _validate_split_args(child_chunk_size, child_overlap)
    if child_chunk_size >= parent_chunk_size:
        raise ValueError("child_chunk_size must be less than parent_chunk_size")

    stripped = text.strip()
    if not stripped:
        return [], []

    parent_structured = split_text_structured(
        stripped,
        chunk_size=parent_chunk_size,
        overlap=parent_overlap,
        structure_aware=structure_aware,
    )
    parents: list[ParentChunkPiece] = []
    children: list[ChildChunkPiece] = []
    global_child_index = 0

    for parent_index, parent_chunk in enumerate(parent_structured):
        parents.append(
            ParentChunkPiece(
                parent_index=parent_index,
                content=parent_chunk.content,
                section_path=parent_chunk.section_path,
            )
        )
        child_structured = split_text_structured(
            parent_chunk.content,
            chunk_size=child_chunk_size,
            overlap=child_overlap,
            structure_aware=structure_aware,
        )
        if not child_structured:
            children.append(
                ChildChunkPiece(
                    parent_index=parent_index,
                    chunk_index=global_child_index,
                    content=parent_chunk.content,
                    section_path=parent_chunk.section_path,
                )
            )
            global_child_index += 1
            continue
        for child_chunk in child_structured:
            merged_path = _merge_section_paths(parent_chunk.section_path, child_chunk.section_path)
            children.append(
                ChildChunkPiece(
                    parent_index=parent_index,
                    chunk_index=global_child_index,
                    content=child_chunk.content,
                    section_path=merged_path,
                )
            )
            global_child_index += 1

    return parents, children


def _clean_context_label(value: str | None) -> str:
    if not value:
        return ""
    cleaned = _CONTROL_CHARS_RE.sub(" ", value)
    cleaned = cleaned.replace("[", "(").replace("]", ")")
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def _strip_extension(name: str) -> str:
    dot = name.rfind(".")
    if dot > 0:
        return name[:dot]
    return name


def format_chunk_with_context(
    content: str,
    *,
    document_name: str | None = None,
    section_path: Sequence[str] = (),
    max_prefix_chars: int = 160,
) -> str:
    """为分块文本拼接简洁、幂等且受长度约束的上下文前缀。"""
    if not content or not content.strip() or max_prefix_chars <= 2:
        return content

    doc_label = _clean_context_label(document_name)
    sections: list[str] = []
    for item in section_path:
        cleaned = _clean_context_label(item)
        if not cleaned:
            continue
        if sections and sections[-1].lower() == cleaned.lower():
            continue
        sections.append(cleaned)

    parts: list[str] = []
    if doc_label:
        parts.append(doc_label)
        doc_stem = _strip_extension(doc_label).lower()
        if sections and sections[0].lower() in {doc_label.lower(), doc_stem}:
            sections = sections[1:]
    parts.extend(sections)

    if not parts:
        return content

    inner = " > ".join(parts)
    prefix = f"[{inner}]"
    if len(prefix) > max_prefix_chars:
        inner_budget = max_prefix_chars - 2  # 预留 '[' 和 ']'
        if inner_budget <= 1:
            prefix = f"[{'…'[:inner_budget]}]"
        else:
            prefix = f"[{inner[: inner_budget - 1].rstrip()}…]"

    leading = content.lstrip()
    if leading == prefix or leading.startswith(f"{prefix}\n"):
        return content
    return f"{prefix}\n{content}"
