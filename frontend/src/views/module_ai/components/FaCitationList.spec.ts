import { mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";

const routerPush = vi.fn();
vi.mock("vue-router", async (importOriginal) => {
  const actual = await importOriginal<typeof import("vue-router")>();
  return {
    ...actual,
    useRouter: () => ({ push: routerPush }),
  };
});

import FaCitationList from "./FaCitationList.vue";

describe("FaCitationList citation navigation", () => {
  beforeEach(() => {
    routerPush.mockReset();
  });

  it("navigates to /ai/document with knowledgeBaseId, documentId, chunkIndex=0 and chunkId", async () => {
    const citation = {
      id: "1",
      title: "部署手册",
      knowledge_base_id: 2,
      document_id: 15,
      chunk_index: 0,
      chunk_id: "doc_15_0",
      snippet: "Nginx 配置说明",
    };
    const wrapper = mount(FaCitationList, { props: { citations: [citation] } });

    const titleBtn = wrapper.get("button.fa-citation-item__title--link");
    await titleBtn.trigger("click");
    expect(routerPush).toHaveBeenCalledTimes(1);
    expect(routerPush).toHaveBeenCalledWith({
      path: "/ai/document",
      query: {
        knowledgeBaseId: "2",
        documentId: "15",
        chunkIndex: "0",
        chunkId: "doc_15_0",
      },
    });
    expect(wrapper.emitted("select")?.[0]).toEqual([citation]);

    await wrapper.get("button.fa-citation-item__jump").trigger("click");
    expect(routerPush).toHaveBeenCalledTimes(2);
  });

  it("does not navigate or show jump entry when document_id is missing or invalid", async () => {
    const wrapper = mount(FaCitationList, {
      props: {
        citations: [
          { id: "builtin", title: "内置帮助文档", snippet: "说明文字" },
          { id: "bad-id-zero", title: "无效文档编号0", document_id: 0 },
          { id: "bad-id-neg", title: "负数文档编号", document_id: -3 },
          { id: "bad-id-nan", title: "NaN文档编号", document_id: Number.NaN },
          {
            id: "bad-id-str",
            title: "字符串文档编号",
            document_id: "15" as unknown as number,
          },
        ],
      },
    });

    expect(wrapper.findAll("button.fa-citation-item__title--link")).toHaveLength(0);
    expect(wrapper.findAll("button.fa-citation-item__jump")).toHaveLength(0);
    await wrapper.get(".fa-citation-item__title").trigger("click");
    expect(routerPush).not.toHaveBeenCalled();
    expect(wrapper.emitted("select")?.[0]?.[0]).toMatchObject({ id: "builtin" });
  });

  it("omits missing or negative chunk_index while still navigating with valid document_id", async () => {
    const wrapper = mount(FaCitationList, {
      props: {
        citations: [
          { id: "no-chunk", title: "无分块引用", document_id: 9 },
          { id: "neg-chunk", title: "负分块引用", document_id: 10, chunk_index: -1 },
        ],
      },
    });

    const jumpButtons = wrapper.findAll("button.fa-citation-item__jump");
    expect(jumpButtons).toHaveLength(2);
    await jumpButtons[0]?.trigger("click");
    expect(routerPush).toHaveBeenLastCalledWith({
      path: "/ai/document",
      query: { documentId: "9" },
    });
    await jumpButtons[1]?.trigger("click");
    expect(routerPush).toHaveBeenLastCalledWith({
      path: "/ai/document",
      query: { documentId: "10" },
    });
  });
});
