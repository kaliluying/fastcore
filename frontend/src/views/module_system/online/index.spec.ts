import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import OnlineAPI, { type OnlineUserItem } from "@/api/module_system/online";
import { confirmDelete } from "@/hooks/core/useConfirm";
import { redirectToLogin } from "@/utils/auth";
import OnlineUserPage from "./index.vue";

vi.mock("@/api/module_system/online", () => ({
  default: {
    list: vi.fn(),
    overview: vi.fn(),
    current: vi.fn(),
    forceLogout: vi.fn(),
    clear: vi.fn(),
  },
}));

vi.mock("@/hooks/core/useConfirm", () => ({
  confirmDelete: vi.fn(),
}));

vi.mock("@/utils/auth", () => ({
  redirectToLogin: vi.fn(),
}));

let wrapper: VueWrapper | undefined;

const sampleRows: OnlineUserItem[] = [
  {
    session_id: "sess-current",
    user_id: 1,
    is_superuser: true,
    user_status: 0,
    name: "管理员",
    user_name: "admin",
    ipaddr: "127.0.0.1",
    login_location: "内网IP",
    os: "macOS",
    browser: "Chrome",
    login_time: "2026-12-02T10:00:00",
    login_type: "PC端",
    is_current: true,
  },
  {
    session_id: "sess-other",
    user_id: 2,
    is_superuser: false,
    user_status: 0,
    name: "演示账号",
    user_name: "demo",
    ipaddr: "10.0.0.8",
    login_location: "上海",
    os: "Windows",
    browser: "Firefox",
    login_time: "2026-12-02T09:30:00",
    login_type: "PC端",
    is_current: false,
  },
];

function createPage() {
  wrapper = mount(OnlineUserPage, {
    global: {
      directives: {
        hasPerm: {},
        loading: {},
      },
      stubs: {
        FaPageHeader: {
          props: ["title", "description"],
          template: '<div><h1>{{ title }}</h1><slot name="actions" /></div>',
        },
        FaAsyncState: {
          props: ["state", "title"],
          template: '<div data-test="async-error">{{ title }}<slot name="action" /></div>',
        },
        ElCard: { template: "<div><slot /></div>" },
        ElForm: { template: "<form><slot /></form>" },
        ElFormItem: { template: "<div><slot /></div>" },
        ElInput: {
          props: ["modelValue", "placeholder"],
          emits: ["update:modelValue"],
          template:
            '<input :value="modelValue" :placeholder="placeholder" @input="$emit(\'update:modelValue\', $event.target.value)" />',
        },
        ElButton: {
          props: ["disabled", "loading"],
          emits: ["click"],
          template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
        },
        ElTable: {
          props: ["data"],
          template:
            '<div><div v-for="row in data" :key="row.session_id" data-test="online-row" /></div>',
        },
        ElTableColumn: true,
        ElTag: { template: "<span><slot /></span>" },
        ElPagination: true,
      },
    },
  });
  return wrapper;
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(OnlineAPI.overview).mockResolvedValue({
    data: {
      data: {
        online_sessions: 2,
        online_users: 2,
        today_login_count: 5,
        today_unique_users: 2,
        today_failed_count: 1,
      },
    },
  } as Awaited<ReturnType<typeof OnlineAPI.overview>>);
  vi.mocked(OnlineAPI.list).mockResolvedValue({
    data: {
      data: {
        items: sampleRows,
        total: 2,
        page_no: 1,
        page_size: 10,
        has_next: false,
      },
    },
  } as Awaited<ReturnType<typeof OnlineAPI.list>>);
  vi.mocked(confirmDelete).mockResolvedValue(undefined);
  vi.mocked(OnlineAPI.forceLogout).mockResolvedValue({
    data: { data: null },
  } as Awaited<ReturnType<typeof OnlineAPI.forceLogout>>);
  vi.mocked(OnlineAPI.clear).mockResolvedValue({
    data: { data: { cleared_count: 1 } },
  } as Awaited<ReturnType<typeof OnlineAPI.clear>>);
});

afterEach(() => {
  wrapper?.unmount();
});

describe("在线用户页面", () => {
  it("加载概览统计与在线会话列表，并支持筛选与强退操作", async () => {
    const page = createPage();
    await flushPromises();

    expect(OnlineAPI.overview).toHaveBeenCalledTimes(1);
    expect(OnlineAPI.list).toHaveBeenCalledWith({
      page_no: 1,
      page_size: 10,
      name: undefined,
      ipaddr: undefined,
      login_location: undefined,
    });
    expect(page.findAll(".online-metric")).toHaveLength(5);
    expect(page.text()).toContain("当前在线会话");
    expect(page.findAll('[data-test="online-row"]')).toHaveLength(2);

    // 触发筛选
    const nameInput = page.find('input[placeholder="输入登录账号或昵称"]');
    await nameInput.setValue("demo");
    const searchBtn = page.findAll("button").find((btn) => btn.text() === "查询");
    await searchBtn?.trigger("click");
    await flushPromises();
    expect(OnlineAPI.list).toHaveBeenLastCalledWith({
      page_no: 1,
      page_size: 10,
      name: "demo",
      ipaddr: undefined,
      login_location: undefined,
    });

    // 强退其他全部会话
    const clearBtn = page.findAll("button").find((btn) => btn.text() === "强退其他全部");
    await clearBtn?.trigger("click");
    await flushPromises();
    expect(confirmDelete).toHaveBeenCalled();
    expect(OnlineAPI.clear).toHaveBeenCalledWith(true);

    // 强退当前会话会跳转登录页
    const vm = page.vm as unknown as {
      handleForceLogout: (row: OnlineUserItem) => Promise<void>;
    };
    await vm.handleForceLogout(sampleRows[0]!);
    expect(OnlineAPI.forceLogout).toHaveBeenCalledWith("sess-current");
    expect(redirectToLogin).toHaveBeenCalled();
  });

  it("列表请求失败时显示错误重试视图", async () => {
    vi.mocked(OnlineAPI.list).mockRejectedValueOnce(new Error("network"));
    const page = createPage();
    await flushPromises();
    expect(page.find('[data-test="async-error"]').exists()).toBe(true);
  });
});
