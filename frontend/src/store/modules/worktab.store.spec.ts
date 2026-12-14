import { createApp } from "vue";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { WorkTab } from "@/types";

const mockRouter = vi.hoisted(() => ({
  currentRoute: { value: { path: "/a" } },
  push: vi.fn((target: { path: string }) => {
    mockRouter.currentRoute.value.path = target.path;
    return Promise.resolve();
  }),
}));

vi.mock("@/router/instance", () => ({
  router: mockRouter,
}));

import { useWorktabStore } from "./worktab.store";

function makeTab(path: string, title = path): WorkTab {
  return {
    path,
    name: path.slice(1).toUpperCase(),
    title,
    keepAlive: true,
  };
}

function initStore() {
  localStorage.clear();
  const pinia = createPinia();
  createApp({}).use(pinia);
  setActivePinia(pinia);
  return useWorktabStore();
}

describe("worktabStore bulk close keeps current aligned with active route", () => {
  beforeEach(() => {
    mockRouter.currentRoute.value.path = "/a";
    mockRouter.push.mockClear();
  });

  it("keeps current on active route during removeRight/removeLeft so removing current later activates neighbor", () => {
    const store = initStore();
    store.openTab(makeTab("/a"));
    store.openTab(makeTab("/b"));
    store.openTab(makeTab("/c"));
    mockRouter.currentRoute.value.path = "/a";
    store.current = store.getTab("/a")!;

    // 停留在 /a 时右键 /b 执行“关闭右侧”，/a 仍在列表中，current 不应偏移到 /b
    store.removeRight("/b");
    expect(store.opened.map((t) => t.path)).toEqual(["/a", "/b"]);
    expect(store.current.path).toBe("/a");
    expect(mockRouter.push).not.toHaveBeenCalled();

    // 再停留在 /b 时右键 /b 的前一项或反向验证 removeLeft：先切回 /c 场景
    store.openTab(makeTab("/c"));
    mockRouter.currentRoute.value.path = "/c";
    store.current = store.getTab("/c")!;
    store.removeLeft("/b");
    expect(store.opened.map((t) => t.path)).toEqual(["/b", "/c"]);
    expect(store.current.path).toBe("/c");
    expect(mockRouter.push).not.toHaveBeenCalled();

    // 随后关闭正在显示的 /c，应当正确激活相邻的 /b
    store.removeTab("/c");
    expect(store.current.path).toBe("/b");
    expect(mockRouter.push).toHaveBeenCalledWith(expect.objectContaining({ path: "/b" }));
  });

  it("moves current and navigates to targetTab when active route is closed by removeOthers", () => {
    const store = initStore();
    store.openTab(makeTab("/a"));
    store.openTab(makeTab("/b"));
    store.openTab(makeTab("/c"));
    mockRouter.currentRoute.value.path = "/a";
    store.current = store.getTab("/a")!;

    store.removeOthers("/b");
    expect(store.opened.map((t) => t.path)).toEqual(["/b"]);
    expect(store.current.path).toBe("/b");
    expect(mockRouter.push).toHaveBeenCalledWith(expect.objectContaining({ path: "/b" }));
  });
});
