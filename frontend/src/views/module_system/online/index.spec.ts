import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import OnlineAPI, { type OnlineLoginRecord, type OnlineUserItem } from "@/api/module_system/online";
import { confirmDelete } from "@/hooks/core/useConfirm";
import { redirectToLogin } from "@/utils/auth";
import OnlineUserPage from "./index.vue";

vi.mock("@/api/module_system/online", () => ({
  default: {
    list: vi.fn(),
    overview: vi.fn(),
    loginRecords: vi.fn(),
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

vi.mock("element-plus", async () => {
  const actual = await vi.importActual<typeof import("element-plus")>("element-plus");
  return {
    ...actual,
    ElMessage: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
  };
});

vi.mock("./components/OnlineWorldMap.vue", () => ({
  default: {
    name: "OnlineWorldMap",
    props: ["selectedSessionId", "refreshKey"],
    emits: ["selectUser"],
    template:
      '<div data-test="online-world-map" :data-selected="selectedSessionId" :data-refresh="refreshKey" />',
  },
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

const sampleLoginRecords: OnlineLoginRecord[] = [
  {
    id: 11,
    username: "admin",
    status: 1,
    login_ip: "127.0.0.1",
    login_location: "内网IP",
    request_os: "macOS",
    request_browser: "Chrome",
    msg: "登录成功",
    created_time: "2026-12-02T10:00:00",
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
        FaSvgIcon: true,
        FaStatusTag: {
          props: ["label", "type"],
          template: '<span data-test="login-status">{{ label }}</span>',
        },
        ElTabs: { template: "<div><slot /></div>" },
        ElTabPane: { template: "<section><slot /></section>" },
        ElInput: {
          props: ["modelValue", "placeholder"],
          emits: ["update:modelValue", "clear", "keyup"],
          template:
            '<input :value="modelValue" :placeholder="placeholder" @input="$emit(\'update:modelValue\', $event.target.value)" />',
        },
        ElButton: {
          props: ["disabled", "loading"],
          emits: ["click"],
          template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
        },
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
  vi.mocked(OnlineAPI.loginRecords).mockResolvedValue({
    data: {
      data: {
        items: sampleLoginRecords,
        total: 1,
        page_no: 1,
        page_size: 10,
        has_next: false,
      },
    },
  } as Awaited<ReturnType<typeof OnlineAPI.loginRecords>>);
  vi.mocked(confirmDelete).mockResolvedValue(undefined);
  vi.mocked(OnlineAPI.forceLogout).mockResolvedValue({
    data: { data: null },
  } as Awaited<ReturnType<typeof OnlineAPI.forceLogout>>);
  vi.mocked(OnlineAPI.clear).mockResolvedValue({
    data: { data: { cleared_count: 1 } },
  } as Awaited<ReturnType<typeof OnlineAPI.clear>>);
});

afterEach(() => {
  vi.useRealTimers();
  wrapper?.unmount();
});

describe("在线用户地图与分栏页面", () => {
  it("渲染 5 张概览卡片、地图联动选中当前会话、并加载在线与最近登录列表", async () => {
    const page = createPage();
    await flushPromises();

    expect(OnlineAPI.overview).toHaveBeenCalledTimes(1);
    expect(OnlineAPI.list).toHaveBeenCalledWith({
      page_no: 1,
      page_size: 10,
      ipaddr: undefined,
      login_location: undefined,
    });
    expect(OnlineAPI.loginRecords).toHaveBeenCalledWith({
      page_no: 1,
      page_size: 10,
      username: undefined,
    });

    expect(page.findAll(".online-stat-card")).toHaveLength(5);
    expect(page.text()).toContain("当前在线会话");
    expect(page.findAll(".online-user-item")).toHaveLength(2);
    expect(page.findAll(".online-login-item")).toHaveLength(1);
    expect(page.get('[data-test="online-world-map"]').attributes("data-selected")).toBe(
      "sess-current"
    );

    // 强退非当前会话会调用 forceLogout 并递增 refreshKey 重载
    const kickButtons = page.findAll("button.online-kick");
    expect(kickButtons).toHaveLength(2);
    await kickButtons[1]!.trigger("click");
    await flushPromises();
    expect(confirmDelete).toHaveBeenCalled();
    expect(OnlineAPI.forceLogout).toHaveBeenCalledWith("sess-other");
    expect(redirectToLogin).not.toHaveBeenCalled();

    // 强退当前会话会跳转登录页
    await kickButtons[0]!.trigger("click");
    await flushPromises();
    expect(OnlineAPI.forceLogout).toHaveBeenCalledWith("sess-current");
    expect(redirectToLogin).toHaveBeenCalled();
  });

  it("支持按 IP 地址与登录位置防抖筛选，并支持强退所有其他会话", async () => {
    vi.useFakeTimers();
    const page = createPage();
    await flushPromises();

    const ipInput = page.find('input[placeholder="IP 地址"]');
    const locationInput = page.find('input[placeholder="登录位置"]');
    await ipInput.setValue("10.0.0.8");
    await locationInput.setValue("上海");
    await vi.advanceTimersByTimeAsync(350);
    await flushPromises();

    expect(OnlineAPI.list).toHaveBeenLastCalledWith({
      page_no: 1,
      page_size: 10,
      ipaddr: "10.0.0.8",
      login_location: "上海",
    });

    const clearBtn = page.findAll("button").find((btn) => btn.text().trim() === "强退所有");
    expect(clearBtn).toBeDefined();
    await clearBtn!.trigger("click");
    await flushPromises();
    expect(OnlineAPI.clear).toHaveBeenCalledWith(true);
  });
});
