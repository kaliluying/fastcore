import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { reactive } from "vue";

const mockRoute = reactive<{
  fullPath: string;
  query: Record<string, string | undefined>;
}>({
  fullPath: "/ai/document",
  query: {},
});

vi.mock("vue-router", async (importOriginal) => {
  const actual = await importOriginal<typeof import("vue-router")>();
  return {
    ...actual,
    useRoute: () => mockRoute,
  };
});

const mockWarning = vi.fn();
vi.mock("element-plus", async (importOriginal) => {
  const actual = await importOriginal<typeof import("element-plus")>();
  return {
    ...actual,
    ElMessage: {
      ...actual.ElMessage,
      warning: (...args: unknown[]) => mockWarning(...args),
      error: vi.fn(),
      success: vi.fn(),
    },
  };
});

const mockOptionselect = vi.fn();
const mockListDocument = vi.fn();
const mockListChunks = vi.fn();

vi.mock("@/api/module_ai/knowledge", () => ({
  default: {
    optionselect: (...args: unknown[]) => mockOptionselect(...args),
    listDocument: (...args: unknown[]) => mockListDocument(...args),
    listChunks: (...args: unknown[]) => mockListChunks(...args),
    downloadDocument: vi.fn(),
    documentContent: vi.fn(),
    updateDocumentContent: vi.fn(),
    replaceDocument: vi.fn(),
    uploadDocument: vi.fn(),
    reindexDocument: vi.fn(),
    deleteDocument: vi.fn(),
  },
}));

vi.mock("@/hooks/core/useAuth", () => ({
  useAuth: () => ({ hasAuth: () => false }),
}));

import DocumentPage from "./index.vue";

const docStub = {
  id: 42,
  knowledge_base_id: 3,
  file_name: "运维手册.md",
  file_type: ".md",
  file_size: 2048,
  parse_status: "success",
  index_status: "success",
  chunk_count: 2,
};

const commonStubs = {
  FaAiPageHeader: { template: "<div><slot name='actions' /></div>" },
  FaAsyncState: { template: "<div class='async-state'><slot name='action' /></div>" },
  ElCard: { template: "<div><slot /></div>" },
  ElForm: { template: "<form><slot /></form>" },
  ElFormItem: { template: "<div><slot /></div>" },
  ElSelect: { template: "<select><slot /></select>" },
  ElOption: true,
  ElInput: true,
  ElButton: { template: "<button><slot /></button>" },
  ElTable: { template: "<div class='el-table'><slot /></div>" },
  ElTableColumn: true,
  ElTooltip: true,
  ElTag: { template: "<span class='el-tag'><slot /></span>" },
  ElPagination: true,
  ElDialog: {
    props: ["modelValue", "title"],
    template: "<div v-if='modelValue' class='el-dialog' :data-title='title'><slot /></div>",
  },
  ElUpload: { template: "<div><slot /></div>" },
  ElIcon: true,
  Upload: true,
};

const mountedWrappers: VueWrapper[] = [];
const mountPage = () => {
  const wrapper = mount(DocumentPage, { global: { stubs: commonStubs } });
  mountedWrappers.push(wrapper);
  return wrapper;
};

describe("DocumentPage citation jump and chunk highlight", () => {
  afterEach(() => {
    mountedWrappers.splice(0).forEach((wrapper) => wrapper.unmount());
  });

  beforeEach(() => {
    vi.clearAllMocks();
    mockRoute.query = {
      knowledgeBaseId: "3",
      documentId: "42",
      chunkIndex: "0",
    };
    mockRoute.fullPath = "/ai/document?knowledgeBaseId=3&documentId=42&chunkIndex=0";
    mockOptionselect.mockResolvedValue({
      data: { data: [{ id: 3, name: "运维知识库" }] },
    });
    mockListDocument.mockResolvedValue({
      data: { data: { items: [docStub], total: 1 } },
    });
    mockListChunks.mockResolvedValue({
      data: {
        data: {
          items: [
            { id: 101, chunk_index: 0, content: "第 0 块内容", token_count: 10 },
            { id: 102, chunk_index: 1, content: "第 1 块内容", token_count: 10 },
          ],
          total: 2,
        },
      },
    });
  });

  it("opens the cited document and highlights chunk index 0", async () => {
    const wrapper = mountPage();
    await flushPromises();
    await flushPromises();

    expect(mockListDocument).toHaveBeenCalledWith(
      expect.objectContaining({ knowledge_base_id: 3 })
    );
    expect(mockListChunks).toHaveBeenCalledWith(42, { page_no: 1, page_size: 10 });
    const highlighted = wrapper.findAll(".document-chunk--highlighted");
    expect(highlighted).toHaveLength(1);
    expect(highlighted[0]?.attributes("data-chunk-index")).toBe("0");
    expect(highlighted[0]?.text()).toContain("引用分块");
    expect(highlighted[0]?.text()).toContain("第 0 块内容");
  });

  it("warns gracefully when the cited document does not exist or is inaccessible", async () => {
    mockRoute.query = {
      knowledgeBaseId: "3",
      documentId: "999",
      chunkIndex: "0",
    };
    mockRoute.fullPath = "/ai/document?knowledgeBaseId=3&documentId=999&chunkIndex=0";
    mockListDocument.mockResolvedValue({
      data: { data: { items: [], total: 0 } },
    });

    const wrapper = mountPage();
    await flushPromises();
    await flushPromises();

    expect(mockWarning).toHaveBeenCalledWith("引用的文档不存在、已删除或当前无权访问");
    expect(wrapper.find(".el-dialog").exists()).toBe(false);
    expect(mockListChunks).not.toHaveBeenCalled();
  });

  it("blocks unauthorized knowledgeBaseId without falling back to other knowledge bases", async () => {
    mockRoute.query = {
      knowledgeBaseId: "88",
      documentId: "42",
      chunkIndex: "0",
    };
    mockRoute.fullPath = "/ai/document?knowledgeBaseId=88&documentId=42&chunkIndex=0";
    mockOptionselect.mockResolvedValue({
      data: { data: [{ id: 3, name: "运维知识库" }] },
    });

    const wrapper = mountPage();
    await flushPromises();
    await flushPromises();

    expect(mockWarning).toHaveBeenCalledWith("引用的文档不存在、已删除或当前无权访问");
    expect(wrapper.find(".el-dialog").exists()).toBe(false);
    expect(mockListChunks).not.toHaveBeenCalled();
  });

  it("highlights chunk by chroma_id when only chunkId is provided", async () => {
    mockRoute.query = {
      knowledgeBaseId: "3",
      documentId: "42",
      chunkId: "kb3_doc42_c1",
    };
    mockRoute.fullPath = "/ai/document?knowledgeBaseId=3&documentId=42&chunkId=kb3_doc42_c1";
    mockListChunks.mockResolvedValue({
      data: {
        data: {
          items: [
            {
              id: 101,
              chroma_id: "kb3_doc42_c0",
              chunk_index: 0,
              content: "第 0 块内容",
              token_count: 10,
            },
            {
              id: 102,
              chroma_id: "kb3_doc42_c1",
              chunk_index: 1,
              content: "目标 chroma_id 内容",
              token_count: 10,
            },
          ],
          total: 2,
        },
      },
    });

    const wrapper = mountPage();
    await flushPromises();
    await flushPromises();

    const highlighted = wrapper.findAll(".document-chunk--highlighted");
    expect(highlighted).toHaveLength(1);
    expect(highlighted[0]?.attributes("data-chunk-index")).toBe("1");
    expect(highlighted[0]?.text()).toContain("目标 chroma_id 内容");
  });

  it("jumps directly to the page containing cross-page chunk_index >= 10", async () => {
    mockRoute.query = {
      knowledgeBaseId: "3",
      documentId: "42",
      chunkIndex: "12",
    };
    mockRoute.fullPath = "/ai/document?knowledgeBaseId=3&documentId=42&chunkIndex=12";
    mockListChunks.mockResolvedValue({
      data: {
        data: {
          items: [{ id: 212, chunk_index: 12, content: "第 12 块内容", token_count: 20 }],
          total: 15,
        },
      },
    });

    const wrapper = mountPage();
    await flushPromises();
    await flushPromises();

    expect(mockListChunks).toHaveBeenCalledWith(42, { page_no: 2, page_size: 10 });
    const highlighted = wrapper.findAll(".document-chunk--highlighted");
    expect(highlighted).toHaveLength(1);
    expect(highlighted[0]?.attributes("data-chunk-index")).toBe("12");
  });

  it("falls back to page 1 when chunkIndex is out of range", async () => {
    mockRoute.query = {
      knowledgeBaseId: "3",
      documentId: "42",
      chunkIndex: "99",
    };
    mockRoute.fullPath = "/ai/document?knowledgeBaseId=3&documentId=42&chunkIndex=99";
    mockListChunks.mockImplementation((_id: number, params: { page_no: number }) => {
      if (params.page_no === 1) {
        return Promise.resolve({
          data: {
            data: {
              items: [{ id: 101, chunk_index: 0, content: "回退首页分块", token_count: 10 }],
              total: 2,
            },
          },
        });
      }
      return Promise.resolve({ data: { data: { items: [], total: 2 } } });
    });

    const wrapper = mountPage();
    await flushPromises();
    await flushPromises();

    expect(mockWarning).toHaveBeenCalledWith("未找到指定的引用分块，可能已被重新索引或删除");
    expect(wrapper.text()).toContain("回退首页分块");
  });

  it("allows reopening the same citation after closing the inspector", async () => {
    const wrapper = mountPage();
    await flushPromises();
    await flushPromises();
    expect(wrapper.find(".el-dialog").exists()).toBe(true);

    // 模拟关闭抽屉
    const inspector = wrapper.findComponent({ name: "DocumentInspector" });
    inspector.vm.$emit("close");
    await flushPromises();
    expect(wrapper.find(".el-dialog").exists()).toBe(false);

    // 模拟再次触发同一引用（路由先变更或重新激活）
    mockRoute.fullPath = "/ai/document?knowledgeBaseId=3&documentId=42&chunkIndex=0&reopen=1";
    await flushPromises();
    await flushPromises();
    expect(wrapper.find(".el-dialog").exists()).toBe(true);
    expect(wrapper.findAll(".document-chunk--highlighted")).toHaveLength(1);
  });
});
