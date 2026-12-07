import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { PluginOption } from "vite";

const VIRTUAL_MODULE_ID = "virtual:iconify-subset";
const RESOLVED_VIRTUAL_MODULE_ID = `\0${VIRTUAL_MODULE_ID}`;
const SUPPORTED_PREFIXES = ["ri", "svg-spinners", "line-md"] as const;
const ICON_PATTERN = /\b(ri|svg-spinners|line-md):([a-z0-9-]+)\b/g;

interface IconifyAliasRecord {
  parent: string;
  [key: string]: unknown;
}

interface IconifyJsonFile {
  prefix: string;
  icons: Record<string, Record<string, unknown>>;
  aliases?: Record<string, IconifyAliasRecord>;
  width?: number;
  height?: number;
}

const FRONTEND_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function walkFiles(dir: string, exts: ReadonlySet<string>, out: string[] = []): string[] {
  if (!fs.existsSync(dir)) return out;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === "node_modules" || entry.name === "__pycache__" || entry.name === "dist") {
      continue;
    }
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      walkFiles(fullPath, exts, out);
    } else if (exts.has(path.extname(entry.name))) {
      out.push(fullPath);
    }
  }
  return out;
}

function collectUsedIcons(): Map<string, Set<string>> {
  const byPrefix = new Map<string, Set<string>>(
    SUPPORTED_PREFIXES.map((prefix) => [prefix, new Set<string>()])
  );

  const scanTargets: Array<{ dir: string; exts: ReadonlySet<string> }> = [
    { dir: path.join(FRONTEND_ROOT, "src"), exts: new Set([".vue", ".ts", ".js", ".json"]) },
    { dir: path.resolve(FRONTEND_ROOT, "../backend/app"), exts: new Set([".py", ".json"]) },
  ];

  for (const target of scanTargets) {
    for (const filePath of walkFiles(target.dir, target.exts)) {
      const content = fs.readFileSync(filePath, "utf-8");
      for (const match of content.matchAll(ICON_PATTERN)) {
        const prefix = match[1];
        const name = match[2];
        if (prefix && name) {
          byPrefix.get(prefix)?.add(name);
        }
      }
    }
  }

  return byPrefix;
}

function buildSubsetCollections(): IconifyJsonFile[] {
  const usedByPrefix = collectUsedIcons();
  const collections: IconifyJsonFile[] = [];

  for (const prefix of SUPPORTED_PREFIXES) {
    const names = usedByPrefix.get(prefix);
    if (!names || names.size === 0) continue;

    const jsonPath = path.join(
      FRONTEND_ROOT,
      "node_modules",
      "@iconify-json",
      prefix,
      "icons.json"
    );
    if (!fs.existsSync(jsonPath)) continue;

    const fullData = JSON.parse(fs.readFileSync(jsonPath, "utf-8")) as IconifyJsonFile;
    const subsetIcons: Record<string, Record<string, unknown>> = {};
    const subsetAliases: Record<string, IconifyAliasRecord> = {};

    const includeName = (iconName: string, seen = new Set<string>()): void => {
      if (seen.has(iconName)) return;
      seen.add(iconName);

      const direct = fullData.icons[iconName];
      if (direct) {
        subsetIcons[iconName] = direct;
        return;
      }

      const alias = fullData.aliases?.[iconName];
      if (alias) {
        subsetAliases[iconName] = alias;
        includeName(alias.parent, seen);
      }
    };

    for (const name of [...names].sort()) {
      includeName(name);
    }

    if (Object.keys(subsetIcons).length === 0 && Object.keys(subsetAliases).length === 0) {
      continue;
    }

    const collection: IconifyJsonFile = {
      prefix: fullData.prefix || prefix,
      icons: subsetIcons,
    };
    if (Object.keys(subsetAliases).length > 0) {
      collection.aliases = subsetAliases;
    }
    if (typeof fullData.width === "number") {
      collection.width = fullData.width;
    }
    if (typeof fullData.height === "number") {
      collection.height = fullData.height;
    }
    collections.push(collection);
  }

  return collections;
}

/**
 * 构建期按需裁剪 Iconify 图标集，仅打包项目实际引用的图标，避免将全量数 MB JSON 打进前端产物。
 */
export default function vitePluginIconifySubset(): PluginOption {
  return {
    name: "fastcore-iconify-subset",
    resolveId(id: string) {
      if (id === VIRTUAL_MODULE_ID) {
        return RESOLVED_VIRTUAL_MODULE_ID;
      }
      return null;
    },
    load(id: string) {
      if (id !== RESOLVED_VIRTUAL_MODULE_ID) {
        return null;
      }
      const collections = buildSubsetCollections();
      return `export const iconifyCollections = ${JSON.stringify(collections)};`;
    },
  };
}
