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

/** 文件名（不含 .svg）→ 懒加载 URL 工厂 */
const loaderByExactName = new Map<string, () => Promise<string>>();
const loadedUrlByExactName = new Map<string, string>();

for (const [fullPath, loader] of Object.entries(raw)) {
  const m = fullPath.match(/\/([^/]+)\.svg$/);
  if (m) {
    loaderByExactName.set(m[1]!, loader);
  }
}

/**
 * 根据 `assets/images/svg` 下的 SVG **文件名（不含扩展名）** 返回已加载地址。
 *
 * @param basename 例如 `python`、`file-json`、`menu-home`
 * @returns 已加载则返回 URL，否则 `undefined`
 */
export function resolveLocalIconUrl(basename: string): string | undefined {
  const key = basename.trim();
  if (!key) return undefined;

  const direct = loadedUrlByExactName.get(key);
  if (direct) return direct;

  const lower = key.toLowerCase();
  for (const [fileBase, url] of loadedUrlByExactName.entries()) {
    if (fileBase.toLowerCase() === lower) {
      return url;
    }
  }

  return undefined;
}

/** 是否能在本地 icons 目录找到对应 SVG */
export function hasLocalIconUrl(basename: string): boolean {
  const key = basename.trim();
  if (!key) return false;
  if (loaderByExactName.has(key)) return true;

  const lower = key.toLowerCase();
  for (const fileBase of loaderByExactName.keys()) {
    if (fileBase.toLowerCase() === lower) {
      return true;
    }
  }
  return false;
}

/** 当前构建中包含的所有本地 SVG 基名（不含 `.svg`），已排序 */
export function listLocalIconBasenames(): string[] {
  return [...loaderByExactName.keys()].sort((a, b) => a.localeCompare(b));
}
