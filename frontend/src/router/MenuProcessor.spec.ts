import { describe, expect, it } from "vitest";

import { MenuProcessor } from "./MenuProcessor";
import { backendMenusToAppRoutes } from "./menuRoutes";

describe("backendMenusToAppRoutes", () => {
  it("keeps button permissions out of dynamic routes", () => {
    const menus = [
      {
        id: 1,
        name: "系统管理",
        type: 1,
        route_name: "System",
        route_path: "/system",
        title: "系统管理",
        children: [
          {
            id: 2,
            name: "用户管理",
            type: 2,
            permission: "module_system:user:query",
            route_name: "User",
            route_path: "user",
            component_path: "module_system/user/index",
            title: "用户管理",
            children: [
              {
                id: 3,
                name: "新增",
                type: 3,
                permission: "module_system:user:create",
                title: "新增",
                route_name: "UserCreateButton",
                route_path: "create",
                component_path: "module_system/user/create",
              },
            ],
          },
        ],
      },
    ] as any;
    const original = structuredClone(menus);
    const routes = backendMenusToAppRoutes(menus);

    expect(JSON.stringify(routes)).toContain("用户管理");
    expect(JSON.stringify(routes)).not.toContain("UserCreateButton");
    expect(JSON.stringify(routes)).not.toContain("module_system/user/create");
    expect(routes[0]?.path).toBe("/system");
    expect(routes[0]?.children?.[0]?.path).toBe("user");
    expect(routes[0]?.children?.[0]?.component).toBe("/module_system/user/index");
    expect(menus).toEqual(original);
    expect(routes[0]?.children).not.toBe(menus[0].children);
  });
});

describe("MenuProcessor.filterEmptyMenus", () => {
  it("drops the children key when every child is filtered out", () => {
    const processor = new MenuProcessor();
    const routes = processor.filterEmptyMenus([
      {
        path: "/system",
        name: "System",
        meta: { title: "System" },
        children: [{ path: "hidden", name: "Hidden", meta: { title: "Hidden" }, component: "" }],
      },
    ]);

    // 空目录整项丢弃；绝不能带着 children: [] 进入路由校验。
    expect(routes).toEqual([]);
  });

  it("keeps a directory that still has visible children", () => {
    const processor = new MenuProcessor();
    const routes = processor.filterEmptyMenus([
      {
        path: "/system",
        name: "System",
        meta: { title: "System" },
        children: [
          {
            path: "user",
            name: "User",
            meta: { title: "User" },
            component: "/module_system/user/index",
          },
        ],
      },
    ]);

    expect(routes[0]?.children).toHaveLength(1);
  });
});
