import { defineComponent, ref } from "vue";
import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ModelConfigPage from "@/views/module_ai/model-config/index.vue";

const { getModelConfig, listProviderModels, updateEmbeddingModelConfig, checkEmbeddingModel } =
  vi.hoisted(() => ({
    getModelConfig: vi.fn(),
    listProviderModels: vi.fn(),
    updateEmbeddingModelConfig: vi.fn(),
    checkEmbeddingModel: vi.fn(),
  }));

vi.mock("@/api/module_ai/chat", () => ({
  default: {
    getModelConfig,
    listProviderModels,
    updateEmbeddingModelConfig,
    checkEmbeddingModel,
  },
}));

vi.mock("@/hooks/core/useAuth", () => ({ useAuth: () => ({ hasAuth: () => true }) }));
vi.mock("element-plus", () => ({ ElMessage: { success: vi.fn() } }));

const AutocompleteStub = defineComponent({
  props: { modelValue: String, fetchSuggestions: Function, placeholder: String },
  emits: ["update:modelValue", "input"],
  setup(props, { emit, expose }) {
    const options = ref<{ value: string }[]>([]);
    expose({
      focus: () =>
        props.fetchSuggestions?.(props.modelValue, (items: { value: string }[]) => {
          options.value = items;
        }),
    });
    return { options, emit };
  },
  template: `
    <div>
      <input data-test="model-input" :placeholder="placeholder" :value="modelValue" @input="emit('update:modelValue', $event.target.value); emit('input', $event.target.value)" />
      <button v-for="item in options" :key="item.value" class="model-option" @click="emit('update:modelValue', item.value)">{{ item.value }}</button>
    </div>
  `,
});

const FormStub = defineComponent({
  setup(_, { expose }) {
    expose({
      validate: () => Promise.resolve(true),
      clearValidate: () => undefined,
    });
  },
  template: "<form><slot /></form>",
});

const SelectStub = defineComponent({
  props: { modelValue: String },
  emits: ["update:modelValue", "change"],
  template: `
    <select :value="modelValue" @change="$emit('update:modelValue', $event.target.value); $emit('change', $event.target.value)">
      <slot />
    </select>
  `,
});

const OptionStub = defineComponent({
  props: { label: String, value: String },
  template: `<option :value="value">{{ label }}<slot /></option>`,
});

const InputStub = defineComponent({
  props: { modelValue: String, placeholder: String, type: String },
  emits: ["update:modelValue"],
  template: `<input :type="type || 'text'" :placeholder="placeholder" :value="modelValue" @input="$emit('update:modelValue', $event.target.value)" />`,
});

const stubs = {
  ElAutocomplete: AutocompleteStub,
  ElButton: { template: "<button @click=\"$emit('click')\"><slot /></button>" },
  ElCard: { template: '<section><slot name="header" /><slot /></section>' },
  ElForm: FormStub,
  ElFormItem: { template: "<div><slot /></div>" },
  ElSelect: SelectStub,
  ElOption: OptionStub,
  ElInput: InputStub,
  ElTag: { template: "<span><slot /></span>" },
  ElDivider: { template: "<hr /><slot />" },
  ElDescriptions: { template: "<div><slot /></div>" },
  ElDescriptionsItem: { template: "<div><slot /></div>" },
  FaAiPageHeader: true,
  UsagePanel: { template: '<div data-test="usage-panel" />' },
};

describe("Model configuration page", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getModelConfig.mockResolvedValue({
      data: {
        data: {
          chat_protocol: "openai",
          openai_base_url: "https://api.example.test/v1",
          openai_model: "old-model",
          openai_api_key_configured: true,
          embedding_provider: "local",
          local_embedding_model: "BAAI/bge-small-zh-v1.5",
          openai_embedding_model: "",
          embedding_base_url: "",
          embedding_api_key_configured: false,
          chroma_persist_dir: "./data/chroma",
          chroma_collection_name: "knowledge_base",
        },
      },
    });
  });

  it("shows fetched models for selection while keeping manual input", async () => {
    listProviderModels.mockResolvedValue({ data: { data: ["model-a", "model-b"] } });
    const wrapper = mount(ModelConfigPage, {
      global: { stubs, directives: { auth: {}, loading: {} } },
    });
    await flushPromises();

    await wrapper
      .findAll("button")
      .find((button) => button.text() === "获取模型")!
      .trigger("click");
    await flushPromises();

    expect(listProviderModels).toHaveBeenCalledWith({
      chat_protocol: "openai",
      openai_base_url: "https://api.example.test/v1",
    });
    expect(wrapper.findAll(".model-option").map((option) => option.text())).toEqual([
      "model-a",
      "model-b",
    ]);

    await wrapper.findAll(".model-option")[1]!.trigger("click");
    expect((wrapper.get('[data-test="model-input"').element as HTMLInputElement).value).toBe(
      "model-b"
    );

    await wrapper.get('[data-test="model-input"]').setValue("custom-model");
    expect((wrapper.get('[data-test="model-input"').element as HTMLInputElement).value).toBe(
      "custom-model"
    );
  });

  it("saves local embedding model configuration", async () => {
    updateEmbeddingModelConfig.mockResolvedValue({
      data: {
        data: {
          chat_protocol: "openai",
          openai_base_url: "https://api.example.test/v1",
          openai_model: "old-model",
          openai_api_key_configured: true,
          embedding_provider: "local",
          local_embedding_model: "BAAI/bge-m3",
          openai_embedding_model: "",
          embedding_base_url: "",
          embedding_api_key_configured: false,
          chroma_persist_dir: "./data/chroma",
          chroma_collection_name: "knowledge_base",
        },
      },
    });

    const wrapper = mount(ModelConfigPage, {
      global: { stubs, directives: { auth: {}, loading: {} } },
    });
    await flushPromises();

    const embeddingCard = wrapper.findAll("section")[1]!;
    await embeddingCard.get("input").setValue("BAAI/bge-m3");
    await embeddingCard
      .findAll("button")
      .find((button) => button.text() === "保存")!
      .trigger("click");
    await flushPromises();

    expect(updateEmbeddingModelConfig).toHaveBeenCalledWith({
      embedding_provider: "local",
      local_embedding_model: "BAAI/bge-m3",
    });
  });

  it("fetches embedding models with embedding scope, verifies dimensions, and saves openai config", async () => {
    listProviderModels.mockResolvedValue({
      data: { data: ["text-embedding-3-small", "text-embedding-3-large"] },
    });
    checkEmbeddingModel.mockResolvedValue({
      data: {
        data: {
          provider: "openai",
          model: "text-embedding-3-large",
          status: "passed",
          dimensions: 1024,
          latency_ms: 42,
          message: "验证通过，向量维度 1024",
        },
      },
    });
    updateEmbeddingModelConfig.mockResolvedValue({
      data: {
        data: {
          chat_protocol: "openai",
          openai_base_url: "https://api.example.test/v1",
          openai_model: "old-model",
          openai_api_key_configured: true,
          embedding_provider: "openai",
          local_embedding_model: "BAAI/bge-small-zh-v1.5",
          openai_embedding_model: "text-embedding-3-large",
          embedding_base_url: "https://embed.example.test/v1",
          embedding_api_key_configured: true,
          chroma_persist_dir: "./data/chroma",
          chroma_collection_name: "knowledge_base",
        },
      },
    });

    const wrapper = mount(ModelConfigPage, {
      global: { stubs, directives: { auth: {}, loading: {} } },
    });
    await flushPromises();

    const embeddingCard = wrapper.findAll("section")[1]!;
    await embeddingCard.get("select").setValue("openai");
    await flushPromises();

    const inputs = embeddingCard.findAll("input");
    await inputs[0]!.setValue("https://embed.example.test/v1");
    await inputs[2]!.setValue("embed-secret");

    await embeddingCard
      .findAll("button")
      .find((button) => button.text() === "获取模型")!
      .trigger("click");
    await flushPromises();

    expect(listProviderModels).toHaveBeenCalledWith({
      chat_protocol: "openai",
      openai_base_url: "https://embed.example.test/v1",
      openai_api_key: "embed-secret",
      scope: "embedding",
    });
    await embeddingCard.findAll(".model-option")[1]!.trigger("click");
    await flushPromises();

    await embeddingCard
      .findAll("button")
      .find((button) => button.text() === "验证向量模型")!
      .trigger("click");
    await flushPromises();

    expect(checkEmbeddingModel).toHaveBeenCalledWith({
      embedding_provider: "openai",
      embedding_base_url: "https://embed.example.test/v1",
      openai_embedding_model: "text-embedding-3-large",
      embedding_api_key: "embed-secret",
    });
    expect(embeddingCard.text()).toContain("维度 1024");

    await embeddingCard
      .findAll("button")
      .find((button) => button.text() === "保存")!
      .trigger("click");
    await flushPromises();

    expect(updateEmbeddingModelConfig).toHaveBeenCalledWith({
      embedding_provider: "openai",
      embedding_base_url: "https://embed.example.test/v1",
      openai_embedding_model: "text-embedding-3-large",
      embedding_api_key: "embed-secret",
    });
  });
});
