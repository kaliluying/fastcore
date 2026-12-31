import { defineComponent, ref } from "vue";
import { flushPromises, shallowMount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import RetrievalView from "./index.vue";

const api = vi.hoisted(() => ({
  optionselect: vi.fn(),
  testRetrieval: vi.fn(),
}));
vi.mock("@/api/module_ai/knowledge", () => ({ default: api }));
vi.mock("vue-router", async (importOriginal) => ({
  ...(await importOriginal<typeof import("vue-router")>()),
  useRoute: () => ({ query: {} }),
}));
vi.mock("@vueuse/core", () => ({ useMediaQuery: () => ref(false) }));
vi.mock("element-plus", () => ({
  ElMessage: { warning: vi.fn(), error: vi.fn(), success: vi.fn() },
}));

const wrapperBox = defineComponent({ template: "<div><slot /><slot name='actions' /></div>" });
const elInputStub = defineComponent({
  name: "ElInput",
  props: ["modelValue", "maxlength"],
  emits: ["update:modelValue"],
  template:
    "<textarea :value='modelValue' :maxlength='maxlength' @input=\"$emit('update:modelValue', $event.target.value)\" />",
});
const elButtonStub = defineComponent({
  name: "ElButton",
  emits: ["click"],
  template: "<button @click=\"$emit('click')\"><slot /></button>",
});
const elAlertStub = defineComponent({
  name: "ElAlert",
  props: ["title"],
  template: "<div role='alert'>{{ title }}</div>",
});

const stubs = {
  FaAiPageHeader: wrapperBox,
  FaAsyncState: wrapperBox,
  QualityPanel: true,
  ElCard: wrapperBox,
  ElForm: wrapperBox,
  ElFormItem: wrapperBox,
  ElDivider: true,
  ElSelect: true,
  ElOption: true,
  ElInputNumber: true,
  ElInput: elInputStub,
  ElButton: elButtonStub,
  ElAlert: elAlertStub,
};

beforeEach(() => {
  vi.resetAllMocks();
  api.optionselect.mockResolvedValue({ data: { data: [{ id: 1, name: "财务库" }] } });
});

describe("retrieval test view", () => {
  it("aligns query maxlength with backend and renders diagnostics and degraded alert", async () => {
    api.testRetrieval.mockResolvedValueOnce({
      data: {
        data: {
          query: "报销流程",
          retrieval_mode: "hybrid",
          alpha_used: 0.4,
          query_type: "keyword",
          elapsed_ms: 12.5,
          degraded_backends: ["vector"],
          filtered_count: 1,
          deduplicated_count: 2,
          rerank_applied: true,
          rerank_elapsed_ms: 8.2,
          rerank_model: "bge-reranker-v2-m3",
          results: [
            {
              content: "报销需附发票",
              metadata: { knowledge_base_id: 1, document_id: 9, chunk_index: 3 },
              rerank_score: 0.9312,
              rrf_score: 0.0164,
              bm25_score: 7.5,
              bm25_rank: 1,
            },
          ],
        },
      },
    });

    const wrapper = shallowMount(RetrievalView, { global: { stubs } });
    await flushPromises();

    const textarea = wrapper.findComponent(elInputStub);
    expect(String(textarea.props("maxlength"))).toBe("8000");

    const vm = wrapper.vm as unknown as {
      form: {
        query: string;
        knowledge_base_ids: number[];
        retrieval_mode?: "vector" | "bm25" | "hybrid";
        alpha?: number;
        score_threshold?: number;
        use_rerank?: boolean;
      };
      testRetrieval: () => Promise<void>;
    };
    vm.form.query = "报销流程";
    vm.form.knowledge_base_ids = [1];
    vm.form.retrieval_mode = "hybrid";
    vm.form.alpha = 0.4;
    vm.form.score_threshold = 0.01;
    vm.form.use_rerank = true;
    await vm.testRetrieval();
    await flushPromises();

    expect(api.testRetrieval).toHaveBeenCalledWith({
      query: "报销流程",
      knowledge_base_ids: [1],
      top_k: 5,
      retrieval_mode: "hybrid",
      alpha: 0.4,
      score_threshold: 0.01,
      use_rerank: true,
    });
    expect(wrapper.findComponent(elAlertStub).props("title")).toContain("vector");
    expect(wrapper.text()).toContain("0.9312");
    expect(wrapper.text()).toContain("0.0164");
    expect(wrapper.text()).toContain("8.20");
    expect(wrapper.text()).toContain("12.50");
    expect(wrapper.text()).toContain("RERANK_MIN_SCORE");
    wrapper.unmount();
  });
});
