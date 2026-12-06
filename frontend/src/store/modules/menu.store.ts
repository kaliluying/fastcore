/**
 * 菜单状态管理模块
 *
 * 提供菜单展示数据和首页路径的状态管理
 *
 * ## 主要功能
 *
 * - 菜单列表存储和管理
 * - 首页路径配置
 * - 菜单宽度配置
 *
 * ## 使用场景
 *
 * - 动态菜单加载和渲染
 * - 路由权限控制
 * - 首页路径动态设置
 *
 * ## 工作流程
 *
 * 1. 获取菜单数据（前端/后端模式）
 * 2. 设置菜单列表和首页路径
 *
 * @module store/modules/menu.store
 * @author FastCore Team
 */
import { defineStore } from "pinia";
import { ref } from "vue";
import type { AppRouteRecord } from "@/types/router";
import { HOME_PAGE_PATH, mergeShellRoutesIntoMenu } from "@/router/staticRoutes";

/**
 * 菜单状态管理
 * 管理应用的菜单列表、首页路径和菜单宽度
 */
export const useMenuStore = defineStore(
  "menuStore",
  () => {
    /** 首页路径 */
    const homePath = ref(HOME_PAGE_PATH);
    /** 菜单列表 */
    const menuList = ref<AppRouteRecord[]>([]);
    /** 菜单宽度 */
    const menuWidth = ref("");

    /**
     * 设置菜单列表
     * @param list 菜单路由记录数组
     */
    const setMenuList = (list: AppRouteRecord[]) => {
      const merged = mergeShellRoutesIntoMenu(list);
      menuList.value = merged;
      setHomePath(HOME_PAGE_PATH);
    };

    /**
     * 获取首页路径
     * @returns 首页路径字符串
     */
    const getHomePath = () => homePath.value;

    /**
     * 设置主页路径
     * @param path 主页路径
     */
    const setHomePath = (path: string) => {
      homePath.value = path;
    };

    return {
      menuList,
      menuWidth,
      setMenuList,
      getHomePath,
      setHomePath,
    };
  },
  {
    persist: {
      pick: ["homePath", "menuWidth"],
    },
  }
);
