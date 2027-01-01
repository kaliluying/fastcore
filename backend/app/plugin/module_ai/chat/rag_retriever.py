"""Lightweight keyword retriever and built-in navigation documents for RAG."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.plugin.module_ai.knowledge.public import cut_chinese_tokens

MAX_QUERY_CHARS = 8_000
MAX_DOCUMENT_CHARS = 6_000
MAX_RAG_CONTEXT_CHARS = 16_000
MAX_CONTEXT_CHARS = MAX_RAG_CONTEXT_CHARS  # 向后兼容别名；Agent 检查点上限请见 agent.runtime_constants.MAX_AGENT_CONTEXT_CHARS
MAX_HISTORY_CHARS = 4_000
MAX_MEMORY_CHARS = 4_000
MAX_MEMORY_ITEM_CHARS = 1_000
MAX_INJECTED_MEMORIES = 10
MAX_UNIVERSAL_PREFERENCE_MEMORIES = 4


def _clip(value: Any, limit: int) -> str:
    """在不可信文本进入提示词或持久化 JSON 前限制其长度。"""
    text = str(value or "")
    return text if len(text) <= limit else f"{text[:limit]}\n[内容已截断]"


@dataclass(slots=True)
class RagDocument:
    """用于为模型回答提供依据的知识检索片段。"""

    content: str
    metadata: dict[str, Any] = field(default_factory=dict)


class Retriever(Protocol):
    async def retrieve(
        self,
        *,
        query: str,
        user_id: str,
        scope_id: str,
        session_id: str | None,
        knowledge_base_ids: list[int] | None = None,
        files: list[dict[str, Any]] | None = None,
    ) -> list[RagDocument]:
        """返回用户查询对应的上下文文档。"""
        ...


_BUILTIN_NAV_SOURCES = frozenset({"system-menu", "ai-menu"})
_ROUTE_PATH_RE = re.compile(r"/[a-z0-9][a-z0-9_/-]*")
_PRIMARY_ROUTE_RE = re.compile(r"路由路径是\s*(/[a-z0-9][a-z0-9_/-]*)")
_COMPOUND_IDENT_RE = re.compile(r"\b[a-z0-9]+(?:[_-][a-z0-9]+)+\b")
_VALID_TOKEN_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")

# 过滤常见中英文虚词、寒暄词与通用动词，避免闲聊或无关提问误召回内置导航文档。
_KEYWORD_STOPWORDS = frozenset(
    {
        "如何",
        "怎么",
        "怎样",
        "怎么样",
        "什么",
        "为什么",
        "哪里",
        "哪儿",
        "哪个",
        "哪些",
        "是否",
        "能否",
        "可以",
        "能不能",
        "请问",
        "一下",
        "帮我",
        "帮忙",
        "麻烦",
        "你好",
        "您好",
        "谢谢",
        "感谢",
        "你是",
        "我是",
        "介绍",
        "解释",
        "解释一下",
        "说明",
        "告诉",
        "这个",
        "那个",
        "这些",
        "那些",
        "这里",
        "那里",
        "现在",
        "目前",
        "最近",
        "今天",
        "一段",
        "一个",
        "一种",
        "一些",
        "一起",
        "一直",
        "一般",
        "以及",
        "或者",
        "还是",
        "但是",
        "不过",
        "因为",
        "所以",
        "如果",
        "关于",
        "使用",
        "需要",
        "想要",
        "进行",
        "通过",
        "支持",
        "提供",
        "查看",
        "用于",
        "页面",
        "功能",
        "操作",
        "内容",
        "信息",
        "相关",
        "问题",
        "帮助",
        "主要",
        "当前",
        "即可",
        "之后",
        "以后",
        "之前",
        "里面",
        "上面",
        "下面",
        "点击",
        "工作",
        "时候",
        "地方",
        "怎么用",
        "在哪",
        "在哪里",
        "the",
        "and",
        "for",
        "are",
        "but",
        "not",
        "you",
        "all",
        "can",
        "her",
        "was",
        "one",
        "our",
        "out",
        "who",
        "how",
        "what",
        "when",
        "where",
        "which",
        "why",
        "this",
        "that",
        "with",
        "from",
        "have",
        "will",
        "your",
        "about",
        "hello",
        "hi",
        "hey",
        "please",
        "thanks",
        "thank",
        "help",
    }
)

# 产品自身标识词：即使出现在多词提问中，也允许召回对应内置帮助文档。
_PRODUCT_BRAND_TERMS = frozenset({"fastcore"})

# 每个内置文档的强锚点词（用于在单核心词短问如“怎么改密码”“权限在哪配”时准确命中）。
_BUILTIN_ANCHOR_TERMS: dict[str, frozenset[str]] = {
    "用户管理": frozenset({"用户"}),
    "角色管理": frozenset({"角色", "权限"}),
    "菜单管理": frozenset({"菜单", "权限"}),
    "系统日志": frozenset({"日志"}),
    "在线用户": frozenset({"在线", "下线"}),
    "FastCore 工作台首页": frozenset({"fastcore", "工作台", "首页"}),
    "个人中心": frozenset({"个人", "中心", "密码", "头像", "主题", "暗黑"}),
    "AI 对话": frozenset({"对话", "提问", "清空", "依据", "反馈", "附件", "用量", "诊断"}),
    "知识库管理": frozenset({"知识库"}),
    "文档管理": frozenset({"文档", "上传", "分块"}),
    "检索测试": frozenset({"检索", "召回", "评测", "top_k", "反馈"}),
    "模型配置": frozenset({"模型", "大模型", "embedding", "向量", "fastembed", "chroma", "用量", "额度"}),
    "会话记录": frozenset({"会话", "记录"}),
}


class KeywordKnowledgeRetriever:
    """模拟 LangChain 检索器接口的小型轻量检索器。

    内置文档为现有后台导航与核心功能提供可用的检索内容，
    复用已预加载的 jieba 分词，并过滤虚词以避免闲聊误召回。
    前端传入的文件内容作为当前请求的临时文档，
    使调用链能够执行轻量的 RAG 流程。
    """

    def __init__(self, documents: list[RagDocument] | None = None, top_k: int = 4) -> None:
        self.documents = documents or self._default_documents()
        self.top_k = top_k

    async def retrieve(
        self,
        *,
        query: str,
        user_id: str,
        scope_id: str,
        session_id: str | None,
        knowledge_base_ids: list[int] | None = None,
        files: list[dict[str, Any]] | None = None,
    ) -> list[RagDocument]:
        candidates = [*self._documents_from_files(files), *self.documents]
        if not candidates:
            return []

        query_tokens = self._tokenize(query)
        if not query_tokens:
            return []

        scored: list[tuple[int, RagDocument]] = []
        for doc in candidates:
            score = self._score(doc, query, query_tokens)
            if score > 0:
                scored.append((score, doc))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [doc for _, doc in scored[: self.top_k]]

    @staticmethod
    def _default_documents() -> list[RagDocument]:
        return [
            RagDocument(
                content="用户管理页面用于维护系统用户，路由路径是 /system/user。",
                metadata={"source": "system-menu", "name": "用户管理"},
            ),
            RagDocument(
                content="角色管理页面用于配置角色和权限，路由路径是 /system/role。",
                metadata={"source": "system-menu", "name": "角色管理"},
            ),
            RagDocument(
                content="菜单管理页面用于维护菜单、按钮和接口权限，路由路径是 /system/menu。",
                metadata={"source": "system-menu", "name": "菜单管理"},
            ),
            RagDocument(
                content="系统日志页面用于查看登录日志和操作日志，路由路径是 /system/log。",
                metadata={"source": "system-menu", "name": "系统日志"},
            ),
            RagDocument(
                content="在线用户页面用于查看当前在线登录会话并执行强制下线，路由路径是 /system/online。",
                metadata={"source": "system-menu", "name": "在线用户"},
            ),
            RagDocument(
                content=(
                    "FastCore 是集系统管理与 AI 知识库于一体的后台工作台，工作台首页路由路径是 /home，"
                    "提供 AI 对话（/ai/chat）、知识库管理（/ai/knowledge）、文档管理（/ai/document）快捷入口，"
                    "以及知识库与文档统计、待处理文档状态、基础服务健康检查与近 7 日登录活动。"
                ),
                metadata={"source": "system-menu", "name": "FastCore 工作台首页"},
            ),
            RagDocument(
                content=(
                    "个人中心页面路由路径是 /profile，可通过右上角用户头像菜单进入，"
                    "用于维护基本资料（姓名、邮箱、手机号、性别）、修改登录密码（/profile?tab=password）"
                    "以及查看并下线登录设备。界面语言切换、明暗主题（暗黑模式）切换与全局搜索位于页面顶部栏。"
                ),
                metadata={"source": "system-menu", "name": "个人中心"},
            ),
            RagDocument(
                content=(
                    "AI 对话页面路由路径是 /ai/chat，支持直接提问、流式回答与多轮对话。"
                    "顶部栏可在「选择知识库（可选）」下拉框勾选一个或多个知识库查找文档并结合资料检索回答，"
                    "点击「清空对话」清空当前页面显示（不会删除已保存的历史会话），"
                    "点击「回答依据」查看引用的知识库文档片段与来源，点击「今日用量」查看调用统计；"
                    "也可在主对话中直接结合所选知识库、运行日志排查故障，并对业务写操作进行变更预览与逐项审批。"
                    "输入框左下角「+」按钮可添加或上传临时文档附件；"
                    "左侧「会话列表」支持「开启新对话」、搜索、重命名和删除会话；"
                    "每条 AI 回答下方可点击「有帮助」或「反馈问题」提交反馈评价。"
                ),
                metadata={"source": "ai-menu", "name": "AI 对话"},
            ),
            RagDocument(
                content=(
                    "知识库管理页面路由路径是 /ai/knowledge，用于新建、编辑、启用或停用以及删除知识库，"
                    "并查看各知识库的文档数与索引状态（可检索、处理中、失败）。"
                    "在知识库列表中可点击「上传文档」「查看文档」进入文档管理（/ai/document），"
                    "或点击「检索测试」进入 /ai/retrieval 验证文档召回效果；"
                    "在 AI 对话（/ai/chat）顶部选择对应知识库即可基于知识库查找文档并生成带引用的回答。"
                ),
                metadata={"source": "ai-menu", "name": "知识库管理"},
            ),
            RagDocument(
                content=(
                    "文档管理页面路由路径是 /ai/document，用于向指定知识库上传文档并跟踪解析与索引进度。"
                    "点击「上传文档」选择目标知识库并上传文件后，系统会自动解析分块并建立向量与 BM25 索引，"
                    "状态变为「可检索」后即可在 AI 对话和检索测试中查找与使用。"
                    "支持按知识库或文件名筛选、点击「查看内容」浏览完整分块、下载原文件、纠错全文、替换文件、重新索引及删除文档。"
                ),
                metadata={"source": "ai-menu", "name": "文档管理"},
            ),
            RagDocument(
                content=(
                    "检索测试页面路由路径是 /ai/retrieval，用于搜索、查找和验证知识库文档的检索召回效果。"
                    "选择目标知识库并输入问题后点击「检索」，可查看命中的文档片段、分块编号与相关性得分，"
                    "并可通过「高级设置」调整返回片段数量（top_k）；"
                    "点击右上角「批量评测与反馈」还可运行批量检索评测并查看回答反馈记录。"
                ),
                metadata={"source": "ai-menu", "name": "检索测试"},
            ),
            RagDocument(
                content=(
                    "模型配置页面路由路径是 /ai/model-config，用于配置大模型（AI 对话模型）与向量模型（Embedding）。"
                    "对话模型支持选择接口协议（OpenAI Chat Completions、OpenAI Responses、Anthropic Claude）、"
                    "填写 API 地址、获取或选择模型名称、配置 API Key，并可通过「验证 3 项能力」测试普通回答、流式输出与工具调用；"
                    "向量模型支持切换本地模型（FastEmbed）或 OpenAI 兼容接口并执行「验证向量模型」，"
                    "页面下方同时展示 Chroma 向量存储状态与用户 AI 用量及每日调用额度。"
                ),
                metadata={"source": "ai-menu", "name": "模型配置"},
            ),
            RagDocument(
                content=(
                    "会话记录页面路由路径是 /ai/memory，用于集中查询、搜索、查看详情、重命名和批量删除历史 AI 对话会话记录。"
                ),
                metadata={"source": "ai-menu", "name": "会话记录"},
            ),
        ]

    @staticmethod
    def _documents_from_files(files: list[dict[str, Any]] | None) -> list[RagDocument]:
        documents: list[RagDocument] = []
        for index, file in enumerate(files or []):
            content = file.get("content") or file.get("text") or file.get("summary")
            if not isinstance(content, str) or not content.strip():
                continue
            name = file.get("name") or file.get("filename") or f"file-{index + 1}"
            documents.append(
                RagDocument(
                    content=_clip(content.strip(), MAX_DOCUMENT_CHARS),
                    metadata={"source": "uploaded-file", "name": str(name)},
                )
            )
        return documents

    @staticmethod
    def _extract_route_paths(text: str) -> set[str]:
        routes: set[str] = set()
        for match in _ROUTE_PATH_RE.finditer(text.lower()):
            route = match.group(0).rstrip("/")
            if len(route) > 1:
                routes.add(route)
        return routes

    @classmethod
    def _tokenize(cls, text: str, *, cut_fn: Any = None) -> set[str]:
        normalized = text.strip().lower()
        if not normalized:
            return set()

        tokens: set[str] = set()

        for route in cls._extract_route_paths(normalized):
            tokens.add(route)
            for segment in re.split(r"[/_\-]+", route.lstrip("/")):
                if len(segment) >= 2 and segment not in _KEYWORD_STOPWORDS:
                    tokens.add(segment)

        for match in _COMPOUND_IDENT_RE.finditer(normalized):
            compound = match.group(0)
            if compound not in _KEYWORD_STOPWORDS:
                tokens.add(compound)
            for part in re.split(r"[_\-]+", compound):
                if len(part) >= 2 and part not in _KEYWORD_STOPWORDS:
                    tokens.add(part)

        tokenizer = cut_fn if cut_fn is not None else cut_chinese_tokens
        for raw in tokenizer(normalized):
            token = raw.strip().lower()
            if not token or not _VALID_TOKEN_RE.search(token):
                continue
            # 过滤 jieba HMM 产生的“哪+单字动词”粘连词（如“哪配”“哪建”“哪加”）。
            if len(token) == 2 and token[0] == "哪":
                continue
            if len(token) >= 2 and token not in _KEYWORD_STOPWORDS:
                tokens.add(token)

        return tokens

    @classmethod
    def _score(cls, doc: RagDocument, query: str, query_tokens: set[str]) -> int:
        if not query_tokens:
            return 0

        content = doc.content.lower()
        doc_name = str(doc.metadata.get("name") or "")
        metadata_text = " ".join(
            str(value) for key, value in doc.metadata.items() if key != "source" and value not in (None, "")
        ).lower()
        searchable = f"{content} {metadata_text}"

        doc_routes = cls._extract_route_paths(searchable)
        primary_routes = {
            match.group(1).rstrip("/") for match in _PRIMARY_ROUTE_RE.finditer(content) if len(match.group(1).rstrip("/")) > 1
        }
        doc_tokens = cls._tokenize(searchable)
        title_tokens = cls._tokenize(doc_name) | _BUILTIN_ANCHOR_TERMS.get(doc_name, frozenset())

        matched_routes = {token for token in query_tokens if token.startswith("/") and token in doc_routes}
        matched_tokens = {token for token in query_tokens if token in doc_tokens or token in doc_routes}
        if not matched_tokens:
            return 0

        is_builtin = doc.metadata.get("source") in _BUILTIN_NAV_SOURCES
        if is_builtin:
            has_route_match = bool(matched_routes)
            has_brand_match = bool(matched_tokens & _PRODUCT_BRAND_TERMS)
            has_single_anchor_match = len(query_tokens) == 1 and bool(matched_tokens & title_tokens)
            # 内置导航文档需满足：命中精确路由 / 提及产品名 / 至少命中 2 个有效词 / 单核心词提问命中文档锚点。
            if not (has_route_match or has_brand_match or len(matched_tokens) >= 2 or has_single_anchor_match):
                return 0

        score = 0
        for token in matched_tokens:
            if token in primary_routes:
                score += 18
            elif token in matched_routes:
                score += 10
            elif token in title_tokens:
                score += 4
            else:
                score += 2

        stripped_query = query.strip().lower()
        if stripped_query and len(stripped_query) >= 2 and stripped_query in searchable:
            score += 4
        return score
