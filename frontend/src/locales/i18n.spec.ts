import { afterEach, describe, expect, it } from "vitest";
import { LanguageEnum } from "@/enums/appEnum";
import { formatMenuTitle } from "@/utils/navigation";
import { currentLocale, setAppLanguage, t } from "./index";
import enMessages from "./langs/en.json";
import zhMessages from "./langs/zh.json";
import { aiEn, aiZh } from "./langs/modules/ai";
import { commonEn, commonZh } from "./langs/modules/common";
import { systemEn, systemZh } from "./langs/modules/system";

type MessageNode = string | readonly MessageNode[] | { readonly [key: string]: MessageNode };

function collectLeafKeys(
  node: MessageNode,
  prefix = "",
  map = new Map<string, string>()
): Map<string, string> {
  if (typeof node === "string") {
    map.set(prefix, node);
    return map;
  }
  if (Array.isArray(node)) {
    node.forEach((item, index) => {
      collectLeafKeys(item, `${prefix}[${index}]`, map);
    });
    return map;
  }
  for (const [key, value] of Object.entries(node)) {
    const nextPrefix = prefix ? `${prefix}.${key}` : key;
    collectLeafKeys(value, nextPrefix, map);
  }
  return map;
}

describe("i18n locale completeness and runtime switching", () => {
  afterEach(() => {
    setAppLanguage(LanguageEnum.ZH);
  });

  it("keeps complete and non-empty key parity between zh and en across all locale modules", () => {
    const zhMerged: MessageNode = {
      ...zhMessages,
      ...commonZh,
      system: systemZh,
      ai: aiZh,
    };
    const enMerged: MessageNode = {
      ...enMessages,
      ...commonEn,
      system: systemEn,
      ai: aiEn,
    };

    const zhLeaves = collectLeafKeys(zhMerged);
    const enLeaves = collectLeafKeys(enMerged);

    const missingInEn = [...zhLeaves.keys()].filter((key) => !enLeaves.has(key));
    const missingInZh = [...enLeaves.keys()].filter((key) => !zhLeaves.has(key));
    const emptyZh = [...zhLeaves.entries()]
      .filter(([, val]) => val.trim().length === 0)
      .map(([k]) => k);
    const emptyEn = [...enLeaves.entries()]
      .filter(([, val]) => val.trim().length === 0)
      .map(([k]) => k);

    expect(missingInEn).toEqual([]);
    expect(missingInZh).toEqual([]);
    expect(emptyZh).toEqual([]);
    expect(emptyEn).toEqual([]);
  });

  it("updates currentLocale, html lang, translations, and dynamic menu labels on language switch", () => {
    expect(currentLocale.value).toBe(LanguageEnum.ZH);
    expect(document.documentElement.lang).toBe("zh-CN");
    expect(formatMenuTitle("用户管理")).toBe("用户管理");
    expect(t("system.user.title")).toBe("用户管理");
    expect(t("ai.chatNavbar.title")).toBe("AI 对话");

    setAppLanguage(LanguageEnum.EN);

    expect(currentLocale.value).toBe(LanguageEnum.EN);
    expect(document.documentElement.lang).toBe("en");
    expect(formatMenuTitle("用户管理")).toBe("Users");
    expect(t("system.user.title")).toBe("Users");
    expect(t("ai.chatNavbar.title")).toBe("AI Chat");

    setAppLanguage(LanguageEnum.ZH);

    expect(currentLocale.value).toBe(LanguageEnum.ZH);
    expect(document.documentElement.lang).toBe("zh-CN");
    expect(formatMenuTitle("用户管理")).toBe("用户管理");
  });
});
