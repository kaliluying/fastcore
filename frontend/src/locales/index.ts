/**
 * 国际化配置
 *
 * 基于 vue-i18n 实现的多语言国际化解决方案。
 * 支持中文和英文切换，自动从本地存储恢复用户的语言偏好。
 *
 * ## 主要功能
 *
 * - 多语言支持 - 支持中文（简体）和英文两种语言
 * - 语言切换 - 运行时动态切换语言，无需刷新页面
 * - 持久化存储 - 自动保存和恢复用户的语言偏好
 * - 全局注入 - 在任何组件中都可以使用 $t 函数进行翻译
 * - 类型安全 - 提供 TypeScript 类型支持
 *
 * ## 支持的语言
 *
 * - zh: 简体中文
 * - en: 英文
 *
 * @module locales
 * @author FastCore Team
 */

import { computed, type App, type Ref } from "vue";
import { createI18n } from "vue-i18n";
import type { I18n, I18nOptions } from "vue-i18n";
import { LanguageEnum } from "@/enums/appEnum";
import { USER_STORE_PERSIST_KEY } from "@/store/modules/userPersistence";

// 同步导入语言文件
import enMessages from "./langs/en.json";
import zhMessages from "./langs/zh.json";
import { commonEn, commonZh } from "./langs/modules/common";
import { systemEn, systemZh } from "./langs/modules/system";
import { aiEn, aiZh } from "./langs/modules/ai";

/**
 * 语言消息对象
 */
const messages = {
  [LanguageEnum.EN]: {
    ...enMessages,
    ...commonEn,
    system: systemEn,
    ai: aiEn,
  },
  [LanguageEnum.ZH]: {
    ...zhMessages,
    ...commonZh,
    system: systemZh,
    ai: aiZh,
  },
};

/**
 * 语言选项列表
 * 用于语言切换下拉框
 */
export const languageOptions = [
  { value: LanguageEnum.ZH, label: "简体中文" },
  { value: LanguageEnum.EN, label: "English" },
];

/**
 * 从存储中获取语言设置
 * @returns 语言设置，如果获取失败则返回默认语言
 */
export const getDefaultLanguage = (): LanguageEnum => {
  try {
    const userStore = localStorage.getItem(USER_STORE_PERSIST_KEY);

    if (userStore) {
      const { language } = JSON.parse(userStore);
      if (language && Object.values(LanguageEnum).includes(language)) {
        return language;
      }
    }
  } catch (error) {
    console.warn("[i18n] 获取语言设置失败:", error);
  }

  return LanguageEnum.ZH;
};

const initialLanguage = getDefaultLanguage();
if (typeof document !== "undefined") {
  document.documentElement.lang = initialLanguage === LanguageEnum.EN ? "en" : "zh-CN";
}

/**
 * i18n 配置选项
 */
const i18nOptions: I18nOptions = {
  locale: initialLanguage,
  legacy: false,
  globalInjection: true,
  fallbackLocale: LanguageEnum.ZH,
  messages,
};

/**
 * i18n 实例
 */
const i18n: I18n = createI18n(i18nOptions);

/** 当前响应式语言枚举 */
export const currentLocale = computed<LanguageEnum>({
  get: () => {
    const loc = (i18n.global.locale as unknown as Ref<string>).value;
    return loc === LanguageEnum.EN ? LanguageEnum.EN : LanguageEnum.ZH;
  },
  set: (val: LanguageEnum) => {
    (i18n.global.locale as unknown as Ref<string>).value = val;
  },
});

/** 同步切换应用语言与 HTML lang 属性 */
export function setAppLanguage(lang: LanguageEnum | string): LanguageEnum {
  const normalized = lang === LanguageEnum.EN ? LanguageEnum.EN : LanguageEnum.ZH;
  currentLocale.value = normalized;
  if (typeof document !== "undefined") {
    document.documentElement.lang = normalized === LanguageEnum.EN ? "en" : "zh-CN";
  }
  return normalized;
}

/**
 * 翻译函数类型
 */
interface Translation {
  (key: string, params?: Record<string, string | number>): string;
}

/**
 * 全局翻译函数
 * 可在任何地方使用，无需导入 useI18n
 */
export const $t = i18n.global.t as Translation;

/** 响应式翻译函数，可在组件、computed 与非组件工具中安全使用 */
export function t(key: string, params?: Record<string, string | number>): string {
  void currentLocale.value;
  return params ? $t(key, params) : $t(key);
}

/** 按菜单/按钮原文映射本地化名称 */
export function translateMenuLabel(label: string): string {
  void currentLocale.value;
  if (!label) return "";
  const fullKey = `menuLabels.${label}`;
  if (i18n.global.te(fullKey)) {
    return $t(fullKey);
  }
  return label;
}

export default i18n;

/**
 * 初始化 i18n（由 `initPlugins` / `main` 注册）
 * @param app Vue 应用实例
 */
export function initI18n(app: App<Element>) {
  app.use(i18n);
}
