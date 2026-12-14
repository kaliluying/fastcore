<!-- 水平菜单 -->
<template>
  <div id="app-menu-top" class="flex-1 overflow-hidden">
    <ElMenu
      :ellipsis="true"
      mode="horizontal"
      :default-active="routerPath"
      :text-color="isDark ? 'var(--fa-gray-800)' : 'var(--fa-gray-700)'"
      :popper-offset="-6"
      background-color="transparent"
      :show-timeout="50"
      :hide-timeout="50"
      popper-class="horizontal-menu-popper"
      class="w-full border-none"
    >
      <FaHorizontalSubmenu
        v-for="item in filteredMenuItems"
        :key="item.path"
        :item="item"
        :isMobile="false"
        :level="0"
      />
    </ElMenu>
  </div>
</template>

<script setup lang="ts">
import type { AppRouteRecord } from "@/types/router";
import { useSettingsStore } from "@stores";

defineOptions({ name: "FaHorizontalMenu" });

const settingStore = useSettingsStore();
const { isDark } = storeToRefs(settingStore);

interface Props {
  /** 菜单列表数据 */
  list: AppRouteRecord[];
}

const route = useRoute();

const props = withDefaults(defineProps<Props>(), {
  list: () => [],
});

/**
 * 过滤后的菜单项列表
 * 只显示未隐藏的菜单项
 */
const filteredMenuItems = computed(() => {
  return filterMenuItems(props.list);
});

/**
 * 当前激活的路由路径
 * 用于菜单高亮显示
 */
const routerPath = computed(() => String(route.meta.activePath || route.path));

const isNavigableRoute = (item: AppRouteRecord): boolean => {
  if (item.meta?.isHide) {
    return false;
  }
  if (item.meta?.shellRoute && item.path?.trim()) {
    return true;
  }
  return !!(
    ((item.path && item.path.trim()) || item.meta.link || item.meta.isIframe === true) &&
    (item.component || item.meta.link || item.meta.isIframe === true)
  );
};

/**
 * 递归过滤菜单项，移除隐藏的菜单
 * 如果一个父菜单的所有子菜单都被隐藏，仅在父菜单自身不可导航时隐藏
 * @param items 菜单项数组
 * @returns 过滤后的菜单项数组
 */
const filterMenuItems = (items: AppRouteRecord[]): AppRouteRecord[] => {
  return items
    .filter((item) => {
      // 如果当前项被隐藏，直接过滤掉
      if (item.meta.isHide) {
        return false;
      }

      // 如果有子菜单，递归过滤子菜单
      if (item.children && item.children.length > 0) {
        const filteredChildren = filterMenuItems(item.children);
        // 目录菜单要求有可见子菜单；页面菜单则允许仅保留自身
        return filteredChildren.length > 0 || isNavigableRoute(item);
      }

      // 叶子节点且未被隐藏，保留
      return true;
    })
    .map((item) => ({
      ...item,
      children: item.children ? filterMenuItems(item.children) : undefined,
    }));
};
</script>

<style scoped>
/* 移除 el-menu 的底边框 */
:deep(.el-menu) {
  border-bottom: none !important;
}

/* 移除一级菜单项的默认样式 */
:deep(.el-menu-item[tabindex="0"]) {
  background-color: transparent !important;
  border: none !important;
}

/* 移除子菜单标题的底边框 */
:deep(.el-menu--horizontal .el-sub-menu__title) {
  padding: 0 30px 0 10px !important;
  border: 0 !important;
}
</style>
