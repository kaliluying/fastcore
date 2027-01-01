"""测试查询分析器和jieba分词

验证短期优化功能：
1. jieba词组分词
2. 查询类型自动识别
3. 动态alpha调整
"""

import pytest

from app.plugin.module_ai.knowledge.query_analyzer import QueryAnalyzer


class TestQueryAnalyzer:
    """查询分析器测试"""

    def test_exact_query_detection(self):
        """测试精确查询识别"""
        analyzer = QueryAnalyzer()

        # 法条编号
        analysis = analyzer.analyze("第123条")
        assert analysis.query_type == "exact"
        assert analysis.suggested_alpha < 0.5  # BM25权重更高

        # GDPR条款
        analysis = analyzer.analyze("GDPR第17条")
        assert analysis.query_type == "exact"

        # 文档编号
        analysis = analyzer.analyze("文档编号ABC123")
        assert analysis.query_type == "exact"

    def test_document_number_pattern_is_grouped(self):
        """文档类编号必须整词命中，不能退化成单个汉字的字符类匹配。"""
        analyzer = QueryAnalyzer()

        assert analyzer.analyze("合同编号 HT2024").query_type == "exact"
        # 旧写法 [文档|合同|协议|政策]\s*[号编码] 会把「文号 12」误判为精确查询。
        assert analyzer.analyze("文号 12").query_type != "exact"

    def test_semantic_query_detection(self):
        """测试语义查询识别"""
        analyzer = QueryAnalyzer()

        # 自然语言问题
        analysis = analyzer.analyze("如何处理合同违约")
        assert analysis.query_type == "semantic"
        assert analysis.suggested_alpha > 0.5  # 向量权重更高

        # 长句语义查询
        analysis = analyzer.analyze("劳动合同中关于员工加班工资的计算方法是什么")
        assert analysis.query_type == "semantic"

    def test_mixed_query_detection(self):
        """测试混合查询识别"""
        analyzer = QueryAnalyzer()

        # 既有关键词又有语义
        analysis = analyzer.analyze("劳动法关于加班的规定")
        assert analysis.query_type in ("mixed", "semantic")

    def test_alpha_adjustment(self):
        """测试alpha动态调整"""
        analyzer = QueryAnalyzer()

        # 精确查询：建议降低alpha（提高BM25权重）
        alpha_exact = analyzer.adjust_alpha(0.5, "第123条")
        assert alpha_exact < 0.5

        # 语义查询：建议提高alpha（提高向量权重）
        alpha_semantic = analyzer.adjust_alpha(0.5, "如何处理违约")
        assert alpha_semantic > 0.5

    def test_citation_detection(self):
        """测试引用标记识别"""
        analyzer = QueryAnalyzer()

        analysis = analyzer.analyze("《劳动法》第123条")
        assert analysis.query_type == "exact"
        assert "has_citation" in analysis.features

    @pytest.mark.parametrize(
        ("query", "expected_feature"),
        [
            ("SESSION_SECURITY.md 里写了哪些会话规则？", "tech_filename"),
            ("查看default.conf配置", "tech_filename"),
            ("docker-compose.yml 怎么配置", "tech_filename"),
            ("rag_eval.py怎么运行", "tech_filename"),
            ("index.vue 的生命周期", "tech_filename"),
            (".env.dev 缺少配置", "tech_filename"),
            ("BM25_FILENAME_BOOST", "tech_upper_snake_case"),
            ("RETRIEVAL_MIN_SCORE 是什么意思？", "tech_upper_snake_case"),
            ("SECRET_KEY 配置说明", "tech_upper_snake_case"),
            ("github_login 和 wx_login 的 unionid 校验规则", "tech_snake_case"),
            ("parent_chunk_id 字段作用", "tech_snake_case"),
            ("expected_revision 返回 409 冲突是什么功能？", "tech_snake_case"),
            ("module_demo:category:create 权限标识和 CRUDBase 在哪里定义？", "tech_permission_code"),
            ("ai:kb:read", "tech_permission_code"),
            ("/ai/document 接口权限", "tech_path"),
            ("/api/v1/users/{id}", "tech_path"),
            ("backend/scripts/rag_eval.py", "tech_path"),
            ("local/no-literal-storage-key 和 G004 检查规则是什么？", "tech_path"),
            ("查看 `unionid` 字段", "tech_backtick_term"),
            ("no-unused-vars", "tech_kebab_case"),
            ("auto-adjust-alpha", "tech_kebab_case"),
            ("PGPASSFILE 和 --writers-stopped 在备份工具里有什么要求？", "tech_kebab_case"),
            ("G004 检查规则", "tech_rule_code"),
            ("123456", "exact_pattern_^\\d+$"),
            ("第十二条规定", "exact_pattern_第\\s*[一二三四五"),
        ],
    )
    def test_technical_exact_query_detection(self, query: str, expected_feature: str):
        """技术标识、文件名、路径、权限码、反引号、kebab-case 均应判为 exact 且 alpha 偏向 BM25。"""
        analyzer = QueryAnalyzer()

        analysis = analyzer.analyze(query)
        assert analysis.query_type == "exact"
        assert analysis.suggested_alpha == pytest.approx(0.3)
        assert expected_feature in analysis.features
        assert analyzer.adjust_alpha(0.5, query) < 0.5

    def test_single_long_identifier_does_not_trigger_long_query(self):
        """无中文且无空格的长技术标识不应触发 long_query 启发式。"""
        analyzer = QueryAnalyzer()

        for token in ("BM25_FILENAME_BOOST", "auto-adjust-alpha", "backend/scripts/rag_eval.py"):
            analysis = analyzer.analyze(token)
            assert analysis.query_type == "exact"
            assert "long_query" not in analysis.features
            assert analysis.confidence == pytest.approx(1.0)

    def test_mixed_strong_semantic_and_identifier(self):
        """强自然语言多问句特征与单个技术标识共存时判为 mixed。"""
        analyzer = QueryAnalyzer()

        analysis = analyzer.analyze("为什么要把 RETRIEVAL_MIN_SCORE 的值调低，区别和影响是什么？")
        assert analysis.query_type == "mixed"
        assert analysis.suggested_alpha == pytest.approx(0.5)

    @pytest.mark.parametrize(
        "query",
        [
            "用户修改密码后，旧设备上的登录状态会不会立刻失效？",
            "为什么不能直接用旧的 oauth_ 用户名来匹配第三方登录账号？",
            "改完登录口令以后，之前开着的网页端会不会被踢下线？",
            "2026-12-31 之前需要完成什么？",
            "CI/CD 和 UI/UX 的区别是什么",
            "普通英文单词 hello world 和 PDF API SQL 说明",
        ],
    )
    def test_semantic_and_non_technical_false_positive_guards(self, query: str):
        """自然语言问题、日期、缩写斜杠、尾下划线前缀不应被技术规则误判为 exact。"""
        analyzer = QueryAnalyzer()

        analysis = analyzer.analyze(query)
        assert analysis.query_type == "semantic"
        assert analysis.suggested_alpha > 0.5
        assert not any(key.startswith("tech_") for key in analysis.features)

    def test_non_identifier_edge_cases_not_exact(self):
        """日期路径、URL 端口、普通时间字符串不应误判为 exact。"""
        analyzer = QueryAnalyzer()

        for query in ("2026/01/01 计划", "http://localhost:8000", "12:30:45"):
            analysis = analyzer.analyze(query)
            assert analysis.query_type != "exact"
            assert not any(key.startswith("tech_") for key in analysis.features)


@pytest.mark.asyncio
class TestJiebaTokenizer:
    """jieba分词器测试"""

    async def test_jieba_word_segmentation(self):
        """测试jieba词组分词"""
        try:
            from app.plugin.module_ai.knowledge.jieba_analyzer import create_jieba_analyzer
        except ImportError:
            pytest.skip("jieba未安装")

        analyzer = create_jieba_analyzer()

        # 测试分词结果
        text = "劳动法第123条规定了员工加班工资的计算方法"
        tokens = list(analyzer(text))

        # 验证分词结果包含词组
        token_texts = [t.text for t in tokens]
        assert "劳动法" in token_texts or "劳动" in token_texts
        assert "123" in token_texts
        assert "员工" in token_texts or "加班" in token_texts

    async def test_jieba_vs_char_tokenizer(self, tmp_path):
        """对比jieba和单字分词"""
        from app.plugin.module_ai.knowledge.bm25_index import BM25KnowledgeIndex

        # 使用jieba分词
        index_jieba = BM25KnowledgeIndex(index_dir=str(tmp_path / "jieba"), tokenizer="jieba")

        # 使用单字分词
        index_char = BM25KnowledgeIndex(index_dir=str(tmp_path / "char"), tokenizer="char")

        chunks = [
            {
                "id": 1,
                "content": "人工智能技术在医疗领域的应用越来越广泛",
                "knowledge_base_id": 1,
                "document_id": 1,
                "chunk_index": 0,
                "file_name": "ai.txt",
            }
        ]

        # 索引相同内容
        await index_jieba.add_chunks(chunks)
        await index_char.add_chunks(chunks)

        # 查询："人工智能"
        results_jieba = await index_jieba.search("人工智能", knowledge_base_ids=[1], top_k=5)
        results_char = await index_char.search("人工智能", knowledge_base_ids=[1], top_k=5)

        # 两者都应该有结果
        assert len(results_jieba) > 0
        assert len(results_char) > 0

        # 清理
        await index_jieba.clear_index()
        await index_char.clear_index()


@pytest.mark.asyncio
class TestDynamicAlphaRetrieval:
    """测试动态alpha检索"""

    async def test_auto_adjust_enabled(self):
        """测试启用自动调整"""
        from app.plugin.module_ai.knowledge.retrieval import KnowledgeRetriever

        retriever = KnowledgeRetriever(
            alpha=0.5,
            auto_adjust_alpha=True,
        )

        # 精确查询应该调整alpha
        alpha_exact = retriever._get_dynamic_alpha("第123条")
        assert alpha_exact != 0.5  # 应该被调整

        # 语义查询应该调整alpha
        alpha_semantic = retriever._get_dynamic_alpha("如何处理违约")
        assert alpha_semantic != 0.5  # 应该被调整

    async def test_auto_adjust_disabled(self):
        """测试禁用自动调整"""
        from app.plugin.module_ai.knowledge.retrieval import KnowledgeRetriever

        retriever = KnowledgeRetriever(
            alpha=0.5,
            auto_adjust_alpha=False,
        )

        # 禁用时应该返回基础alpha
        alpha = retriever._get_dynamic_alpha("第123条")
        assert alpha == 0.5

        alpha = retriever._get_dynamic_alpha("如何处理违约")
        assert alpha == 0.5


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])
