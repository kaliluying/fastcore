<!-- 顶部栏 -->
<template>
  <div
    class="fa-header-shell w-full bg-transparent"
    :class="[
      tabStyle === 'tab-card' || tabStyle === 'tab-google' || tabStyle === 'tab-default'
        ? 'max-sm:mb-3'
        : '',
    ]"
  >
    <div class="fa-header-main">
      <div
        class="relative box-border flex justify-between h-15 leading-15 select-none"
        :class="[
          tabStyle === 'tab-card' || tabStyle === 'tab-google' || tabStyle === 'tab-default'
            ? 'border-b border-(--fa-card-border)'
            : '',
        ]"
      >
        <div
          class="fa-header-context flex items-center flex-1 min-w-0 leading-15"
          :style="{ display: 'flex' }"
        >
          <!-- 系统信息：Logo + 标题一并受「显示应用 Logo」控制 -->
          <div
            class="flex items-center cursor-pointer"
            @click="toHome"
            v-if="isTopMenu && showAppLogo"
          >
            <FaLogo class="pl-4.5" :src="headerLogoSrc" />
            <p v-if="width >= 1400" class="my-0 mx-2 ml-2 text-lg">{{ headerSystemName }}</p>
          </div>

          <FaLogo
            v-if="showAppLogo"
            class="hidden! pl-3.5 overflow-hidden align-[-0.15em] fill-current"
            :src="headerLogoSrc"
            @click="toHome"
          />

          <!-- 菜单按钮 -->
          <FaIconButton
            v-if="isLeftMenu && shouldShowMenuButton"
            icon="ri:menu-2-fill"
            :label="menuOpen ? t('header.collapseNav') : t('header.expandNav')"
            :aria-expanded="menuOpen"
            class="ml-3 max-sm:ml-[7px]"
            @click="visibleMenu"
          />

          <!-- 刷新按钮 -->
          <FaIconButton
            v-if="shouldShowRefreshButton"
            icon="ri:refresh-line"
            :label="t('header.refreshPage')"
            class="ml-3! refresh-btn max-sm:hidden!"
            :style="{ marginLeft: !isLeftMenu ? '10px' : '0' }"
            @click="reload"
          />

          <!-- 面包屑 -->
          <FaBreadcrumb
            v-if="(shouldShowBreadcrumb && isLeftMenu) || (shouldShowBreadcrumb && isDualMenu)"
          />

          <!-- 顶部菜单 -->
          <FaHorizontalMenu v-if="isTopMenu" :list="menuList" />

          <!-- 混合菜单-顶部 -->
          <FaMixedMenu v-if="isTopLeftMenu" :list="menuList" />
        </div>

        <div id="app-header-toolbar" class="fa-header-tools flex items-center gap-2.5">
          <!-- 搜索 -->
          <button
            v-if="shouldShowGlobalSearch"
            type="button"
            :aria-label="$t('topBar.search.title')"
            class="flex items-center justify-between w-40 h-9 px-2.5 cursor-pointer border border-g-400 rounded-custom-sm max-md:hidden! transition-colors duration-150"
            @click="openSearchDialog"
          >
            <div class="flex items-center">
              <FaSvgIcon icon="ri:search-line" class="text-sm text-g-500" />
              <span class="ml-1 text-xs font-normal text-g-500">{{
                $t("topBar.search.title")
              }}</span>
            </div>
            <div class="flex items-center h-5 px-1.5 text-g-500/80 border border-g-400 rounded">
              <FaSvgIcon v-if="isWindows" icon="vaadin:ctrl-a" class="text-sm" />
              <FaSvgIcon v-else icon="ri:command-fill" class="text-xs" />
              <span class="ml-0.5 text-xs">k</span>
            </div>
          </button>

          <!-- 全屏按钮 -->
          <FaIconButton
            v-if="shouldShowFullscreen"
            :icon="isFullscreen ? 'ri:fullscreen-exit-line' : 'ri:fullscreen-fill'"
            :label="isFullscreen ? t('header.exitFullscreen') : t('header.enterFullscreen')"
            :class="[!isFullscreen ? 'full-screen-btn' : 'exit-full-screen-btn', 'ml-3']"
            class="max-md:hidden!"
            @click="toggleFullScreen"
          />

          <!-- 组件尺寸 default/large/small（沿用旧版持久化开关 showSizeSelect） -->
          <div
            v-if="shouldShowSizeSelect"
            class="flex items-center justify-center ml-1 max-md:hidden!"
          >
            <FaSizeSelect />
          </div>

          <!-- 国际化按钮 -->
          <ElDropdown
            @command="changeLanguage"
            popper-class="langDropDownStyle"
            v-if="shouldShowLanguage"
          >
            <FaIconButton
              icon="ri:translate-2"
              :label="t('header.switchLanguage')"
              class="language-btn text-[19px]"
            />
            <template #dropdown>
              <ElDropdownMenu>
                <div v-for="item in languageOptions" :key="item.value" class="lang-btn-item">
                  <ElDropdownItem
                    :command="item.value"
                    :class="{ 'is-selected': locale === item.value }"
                  >
                    <span class="menu-txt">{{ item.label }}</span>
                    <FaSvgIcon icon="ri:check-fill" v-if="locale === item.value" />
                  </ElDropdownItem>
                </div>
              </ElDropdownMenu>
            </template>
          </ElDropdown>

          <!-- 主题切换按钮 -->
          <FaIconButton
            v-if="shouldShowThemeToggle"
            @click="themeAnimation"
            :icon="isDark ? 'ri:sun-fill' : 'ri:moon-line'"
            :label="isDark ? t('header.switchLightTheme') : t('header.switchDarkTheme')"
          />

          <!-- 用户头像、菜单 -->
          <FaUserMenu />
        </div>
      </div>
    </div>

    <!-- 标签页 -->
    <FaWorkTab />
  </div>
</template>

<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { useFullscreen, useWindowSize } from "@vueuse/core";
import { LanguageEnum, MenuTypeEnum } from "@/enums/appEnum";
import { useSettingsStore, useMenuStore, useUserStore } from "@stores";
import AppConfig from "@/config";
import { languageOptions, t } from "@/locales";
import { mittBus, themeAnimation } from "@utils";
import { useCommon } from "@/hooks/core/useCommon";
import { useHeaderBar } from "@/hooks/core/useHeaderBar";
import { navigateToHome as navigateToHomeRoute } from "@/router/homeNavigation";
import FaUserMenu from "./widgets/FaUserMenu.vue";

defineOptions({ name: "FaHeaderBar" });

// 检测操作系统类型
const isWindows = navigator.userAgent.includes("Windows");

const router = useRouter();
const { locale } = useI18n();
const { width } = useWindowSize();

const settingStore = useSettingsStore();
const userStore = useUserStore();
const menuStore = useMenuStore();

/** 使用应用内置站点名称与 Logo */
const headerLogoSrc = computed(() => undefined);

const headerSystemName = computed(() => AppConfig.systemInfo.name);

// 顶部栏功能配置
const {
  shouldShowMenuButton,
  shouldShowRefreshButton,
  shouldShowBreadcrumb,
  shouldShowGlobalSearch,
  shouldShowFullscreen,
  shouldShowLanguage,
  shouldShowThemeToggle,
  shouldShowSizeSelect,
} = useHeaderBar();

const { menuOpen, menuType, isDark, tabStyle, showAppLogo } = storeToRefs(settingStore);

const { language } = storeToRefs(userStore);
const { menuList } = storeToRefs(menuStore);

// 菜单类型判断
const isLeftMenu = computed(() => menuType.value === MenuTypeEnum.LEFT);
const isDualMenu = computed(() => menuType.value === MenuTypeEnum.DUAL_MENU);
const isTopMenu = computed(() => menuType.value === MenuTypeEnum.TOP);
const isTopLeftMenu = computed(() => menuType.value === MenuTypeEnum.TOP_LEFT);

const { isFullscreen, toggle: toggleFullscreen } = useFullscreen();

onMounted(() => {
  initLanguage();
});

/**
 * 切换全屏状态
 */
const toggleFullScreen = (): void => {
  toggleFullscreen();
};

/**
 * 切换菜单显示/隐藏状态
 */
const visibleMenu = (): void => {
  settingStore.setMenuOpen(!menuOpen.value);
};

const { refresh } = useCommon();

/**
 * 跳转到首页
 */
const toHome = (): void => {
  void navigateToHomeRoute(router);
};

/**
 * 刷新页面
 * @param {number} time - 延迟时间，默认为0毫秒
 */
const reload = (time: number = 0): void => {
  setTimeout(() => {
    refresh();
  }, time);
};

/**
 * 初始化语言设置
 */
const initLanguage = (): void => {
  userStore.setLanguage(language.value || LanguageEnum.ZH);
  locale.value = userStore.language;
};

/**
 * 切换系统语言
 * @param {LanguageEnum} lang - 目标语言类型
 */
const changeLanguage = (lang: LanguageEnum): void => {
  if (locale.value === lang && userStore.language === lang) return;
  locale.value = lang;
  userStore.setLanguage(lang);
};

/**
 * 打开全局搜索对话框
 */
const openSearchDialog = (): void => {
  mittBus.emit("openSearchDialog");
};
</script>

<style lang="scss" scoped>
.w-full {
  padding: 0 28px;
  background: var(--fa-color-surface);
  border-bottom: 1px solid var(--fa-color-border);
  box-shadow: none;
}

.fa-header-shell {
  background: transparent;
}

.relative.box-border {
  height: 64px;
  padding: 0 4px;
  line-height: 64px;
  background: transparent;
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

html.dark .relative.box-border {
  background: transparent;
}

/* 工具栏保持克制的状态反馈，通过内容变化传达状态，避免装饰动效分散注意力。 */
#app-header-toolbar :deep(.fa-icon-button),
#app-header-toolbar :deep(.el-button) {
  border-radius: 8px;
  transition:
    background-color 0.16s ease,
    border-color 0.16s ease,
    color 0.16s ease;
}

#app-header-toolbar :deep(.fa-icon-button:hover) {
  background: color-mix(in srgb, var(--theme-color) 8%, var(--default-box-color));
}

#app-header-toolbar :deep(.fa-icon-button:focus-visible) {
  outline: none;
  box-shadow: var(--fa-focus-ring);
}

.language-btn,
.full-screen-btn,
.exit-full-screen-btn {
  border: 1px solid transparent;
}

#app-header-toolbar .flex.items-center.justify-between {
  padding: 0 12px;
  background: var(--fa-glass-bg-inset, var(--fa-color-surface-raised));
  border: 1px solid var(--fa-glass-border, var(--fa-card-border));
  border-radius: 9999px;
  box-shadow: 0 1px 2px rgb(15 23 42 / 2%);
  transition: all 0.2s cubic-bezier(0.16, 1, 0.3, 1);
}

#app-header-toolbar .flex.items-center.justify-between:hover {
  background: var(--fa-glass-bg-hover, var(--fa-color-surface));
  border-color: color-mix(in srgb, var(--theme-color) 40%, var(--fa-glass-border));
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--theme-color) 12%, transparent);
}

#app-header-toolbar .flex.items-center.h-5 {
  background: var(--fa-glass-bg-elevated);
  border-color: var(--fa-glass-border);
  border-radius: 6px;
}

@media screen and (width <= 768px) {
  .w-full {
    padding: 0 12px;
  }

  .fa-header-tools {
    gap: 4px;
  }

  :deep(.fa-icon-button) {
    min-width: 44px;
    min-height: 44px;
  }

  .logo2 {
    display: block !important;
  }
}

@media screen and (width <= 640px) {
  .btn-box {
    width: 40px;
  }
}
</style>
