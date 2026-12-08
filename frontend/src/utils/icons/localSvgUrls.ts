/**
 * 索引 `src/assets/images/svg/*.svg` 文件名列表，供图标选择器等组件同步读取。
 *
 * 使用非 eager 的 `import.meta.glob` 避免将上百个历史 SVG 以 Base64 Data URL 打包进首屏入口。
 *
 * @module utils/icons/localSvgUrls
 */

const raw = import.meta.glob("../../assets/images/svg/*.svg", {
  eager: false,
  query: "?url",
  import: "default",
}) as Record<string, () => Promise<string>>;

const localIconBasenames = Object.keys(raw)
  .map((fullPath) => fullPath.match(/\/([^/]+)\.svg$/)?.[1])
  .filter((name): name is string => Boolean(name))
  .sort((a, b) => a.localeCompare(b));

/** 当前构建中包含的所有本地 SVG 基名（不含 `.svg`），已排序 */
export function listLocalIconBasenames(): string[] {
  return [...localIconBasenames];
}
