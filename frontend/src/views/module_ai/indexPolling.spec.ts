import { defineComponent, h, KeepAlive, nextTick, ref } from "vue";
import { enableAutoUnmount, flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import KnowledgePage from "./knowledge/index.vue";
import DocumentPage from "./document/index.vue";

const api = vi.hoisted(() => ({ list: vi.fn(), options: vi.fn() }));
vi.mock("@/api/module_ai/knowledge", () => ({
  default: { listKnowledgeBase: api.list, listDocument: api.list, optionselect: api.options },
}));
vi.mock("vue-router", () => ({
  useRoute: () => ({ query: { knowledge_base_id: "7", upload: "1" } }),
  useRouter: () => ({}),
}));
vi.mock("@/hooks/core/useAuth", () => ({ useAuth: () => ({ hasAuth: () => true }) }));

const panel = { template: "<div><slot /></div>" };
const stubs = {
  ...Object.fromEntries(
    "ElInput ElSelect ElOption ElTableColumn ElTag ElSwitch ElDialog ElDropdown ElDropdownItem ElDropdownMenu ElIcon ElPagination ElTooltip ElUpload DocumentInspector FaAiPageHeader"
      .split(" ")
      .map((name) => [name, true])
  ),
  ElCard: panel,
  ElForm: panel,
  ElFormItem: panel,
  ElButton: { template: "<button><slot /></button>" },
  ElDialog: { props: ["modelValue"], template: "<dialog :open='modelValue' />" },
  ElTable: {
    props: ["data"],
    template: "<output>{{ data.map(row => row.id).join(',') }}</output>",
  },
  FaAsyncState: { props: ["title"], template: "<aside>{{ title }}<slot name='action' /></aside>" },
};

enableAutoUnmount(afterEach);
let visibility: DocumentVisibilityState;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  visibility = "visible";
  vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visibility);
  api.list.mockReset();
  api.options.mockResolvedValue({ data: { data: [] } });
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it("文档深链在选项返回前离页，不应迟开上传框或补发首载请求", async () => {
  let finish!: () => void;
  api.options.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = () => resolve({ data: { data: [{ id: 7 }] } });
      })
  );
  api.list.mockResolvedValue({ data: { data: { items: [], total: 0 } } });
  const shown = ref(true);
  const wrapper = mount(
    defineComponent(() => () => h(KeepAlive, () => (shown.value ? h(DocumentPage) : null))),
    { global: { stubs } }
  );
  expect(wrapper.get("dialog").element.open).toBe(false);
  shown.value = false;
  await nextTick();
  finish();
  await flushPromises();
  expect(api.list).not.toHaveBeenCalled();
  shown.value = true;
  await flushPromises();
  expect(wrapper.get("dialog").element.open).toBe(false);
  expect(api.list).toHaveBeenCalledTimes(1);
  expect(api.list).toHaveBeenCalledWith(expect.objectContaining({ knowledge_base_id: 7 }));
});

describe.each([
  { name: "知识库", page: KnowledgePage, pending: { indexing_document_count: 1 } },
  { name: "文档", page: DocumentPage, pending: { index_status: "indexing" } },
])("$name 索引状态列表", ({ page, pending }) => {
  const response = (id: number, processing = false) => ({
    data: {
      data: { items: [{ id, index_status: "success", ...(processing ? pending : {}) }], total: 1 },
    },
  });
  const open = async () => {
    const shown = ref(true);
    const wrapper = mount(
      defineComponent(() => () => h(KeepAlive, () => (shown.value ? h(page) : null))),
      {
        global: { stubs },
      }
    );
    await flushPromises();
    const query = () =>
      wrapper
        .findAll("button")
        .find((button) => button.text() === "查询")!
        .trigger("click");
    return { wrapper, shown, query };
  };

  it("只采用最新查询结果，离页作废在途结果，回来只请求一次", async () => {
    let finishOld!: (payload: ReturnType<typeof response>) => void;
    api.list.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishOld = resolve;
        })
    );
    const { wrapper, shown, query } = await open();
    api.list.mockResolvedValueOnce(response(2, true));
    await query();
    await flushPromises();
    finishOld(response(1));
    await flushPromises();
    expect(wrapper.get("output").text()).toBe("2");
    let failOld!: () => void;
    api.list.mockImplementationOnce(
      () =>
        new Promise((_, reject) => {
          failOld = () => reject(Error("stale"));
        })
    );
    await vi.advanceTimersByTimeAsync(2000);
    shown.value = false;
    await nextTick();
    await vi.advanceTimersByTimeAsync(6000);
    api.list.mockResolvedValueOnce(response(3));
    shown.value = true;
    await flushPromises();
    failOld();
    await flushPromises();
    await vi.advanceTimersByTimeAsync(6000);
    expect(api.list).toHaveBeenCalledTimes(4);
    expect(wrapper.get("output").text()).toBe("3");
    expect(wrapper.find("aside").exists()).toBe(false);
  });

  it("后台连续失败三次后停止，手动刷新保留查询并恢复", async () => {
    api.list.mockResolvedValueOnce(response(1, true)).mockRejectedValue(Error("offline"));
    const { wrapper, query } = await open();
    await vi.advanceTimersByTimeAsync(12000);
    expect(api.list).toHaveBeenCalledTimes(4);
    expect(wrapper.get("output").text()).toBe("1");
    expect(wrapper.get("aside").text()).toContain("刷新失败");
    api.list.mockResolvedValueOnce(response(2, true)).mockResolvedValueOnce(response(3));
    await query();
    await flushPromises();
    await vi.advanceTimersByTimeAsync(2000);
    expect(wrapper.get("output").text()).toBe("3");
    expect(api.list.mock.calls[0]).toEqual(api.list.mock.calls[5]);
  });

  it("隐藏时不轮询，恢复可见后最多自动刷新六十次", async () => {
    api.list.mockResolvedValue(response(1, true));
    const { wrapper } = await open();
    visibility = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    await nextTick();
    await vi.advanceTimersByTimeAsync(6000);
    expect(api.list).toHaveBeenCalledTimes(1);
    visibility = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    await nextTick();
    await vi.advanceTimersByTimeAsync(130000);
    expect(api.list).toHaveBeenCalledTimes(62);
    expect(wrapper.get("aside").text()).toContain("自动刷新已暂停");
  });
});
