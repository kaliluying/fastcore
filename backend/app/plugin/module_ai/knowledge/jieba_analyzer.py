"""jieba中文分词器包装。

支持词组级分词，提升中文检索准确率。
"""

from __future__ import annotations

from whoosh.analysis import Analyzer, Token


class JiebaAnalyzer(Analyzer):
    """基于jieba的中文分词器。

    相比单字分词，词组级分词能更好地保留语义：
    - 单字："劳动法" → ["劳", "动", "法"]
    - 词组："劳动法" → ["劳动法", "劳动", "法"]

    优势：
    - 保留完整词组语义
    - 提升精确匹配准确率
    - 支持自定义词典

    注意：继承Analyzer并实现pickle支持方法
    """

    def __init__(self, use_paddle: bool = False):
        """初始化jieba分词器。

        Args:
            use_paddle: 是否使用paddle模式（更准确但需要额外依赖）
        """
        self.use_paddle = use_paddle

    def __eq__(self, other):
        """支持相等性比较。"""
        return isinstance(other, JiebaAnalyzer) and self.use_paddle == other.use_paddle

    def __repr__(self):
        """支持repr。"""
        return f"JiebaAnalyzer(use_paddle={self.use_paddle})"

    def __getstate__(self):
        """支持pickle序列化。"""
        return {"use_paddle": self.use_paddle}

    def __setstate__(self, state):
        """支持pickle反序列化。"""
        self.use_paddle = state.get("use_paddle", False)

    def __call__(self, value: str, **kwargs):
        """分词主入口。

        Args:
            value: 待分词文本

        Yields:
            Token对象
        """
        words = cut_chinese_tokens(value, use_paddle=self.use_paddle)

        # 生成Whoosh Token对象
        pos = 0
        for word in words:
            # 查找词在原文中的位置
            start_pos = value.find(word, pos)
            if start_pos >= 0:
                end_pos = start_pos + len(word)
                pos = end_pos
            else:
                # 找不到位置，使用估计值
                start_pos = pos
                end_pos = pos + len(word)
                pos = end_pos

            # whoosh 的 Token 属性由 __init__ 的 **kwargs 写入
            yield Token(
                text=word.lower(),
                pos=start_pos,
                endpos=end_pos,
                startchar=start_pos,
                endchar=end_pos,
            )

    def add_word(self, word: str, freq: int | None = None, tag: str | None = None):
        """添加自定义词。

        Args:
            word: 词语
            freq: 词频（可选）
            tag: 词性（可选）
        """
        try:
            import jieba
        except ImportError as exc:
            raise RuntimeError("jieba is required for JiebaAnalyzer") from exc

        if freq is not None and tag is not None:
            jieba.add_word(word, freq, tag)
        elif freq is not None:
            jieba.add_word(word, freq)
        else:
            jieba.add_word(word)

    def load_userdict(self, dict_path: str):
        """加载自定义词典。

        Args:
            dict_path: 词典文件路径
        """
        try:
            import jieba
        except ImportError as exc:
            raise RuntimeError("jieba is required for JiebaAnalyzer") from exc

        jieba.load_userdict(dict_path)


def cut_chinese_tokens(text: str, *, use_paddle: bool = False) -> list[str]:
    """使用已预加载的 jieba 分词器切分文本，返回去空白后的词项列表。"""
    if not text or not text.strip():
        return []
    try:
        import jieba
    except ImportError as exc:
        raise RuntimeError("jieba is required for JiebaAnalyzer") from exc

    # jieba.cut 在运行时支持 use_paddle，但 ty 推断指向了未声明该参数的内部 _pcut 签名
    words = jieba.cut(text, use_paddle=True) if use_paddle else jieba.cut(text, cut_all=False)  # ty: ignore[unknown-argument]
    return [cleaned for word in words if (cleaned := word.strip())]


def create_jieba_analyzer(use_paddle: bool = False) -> JiebaAnalyzer:
    """创建jieba分词器工厂函数。

    Args:
        use_paddle: 是否使用paddle模式

    Returns:
        JiebaAnalyzer实例
    """
    return JiebaAnalyzer(use_paddle=use_paddle)


def preload_jieba() -> None:
    """应用启动时预触发 jieba 词典加载，消除首次检索的 1-2 秒等待。"""
    try:
        import jieba

        from app.core.logger import logger

        jieba.lcut("预热")  # 触发词典加载
        logger.info("✅ jieba 词典预加载完成")
    except ImportError:
        pass
