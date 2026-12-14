import { defineConfig, loadEnv, type ConfigEnv } from "vite";
import vue from "@vitejs/plugin-vue";
import autoprefixer from "autoprefixer";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "url";
import vueDevTools from "vite-plugin-vue-devtools";
import viteCompression from "vite-plugin-compression";
import Components from "unplugin-vue-components/vite";
import AutoImport from "unplugin-auto-import/vite";
import ElementPlus from "unplugin-element-plus/vite";
import { ElementPlusResolver } from "unplugin-vue-components/resolvers";
import tailwindcss from "@tailwindcss/vite";
import vitePluginStart from "./build/vitePluginStart.ts";
import vitePluginIconifySubset from "./build/vitePluginIconifySubset.ts";
import { sourceAliases } from "./build/sourceAliases.mjs";
import pkg from "./package.json" with { type: "json" };

const { version } = pkg;

const __dirname = path.dirname(fileURLToPath(import.meta.url));

const buildTimestamp = Date.now();

const __APP_INFO__ = {
  // 仅向客户端暴露运行时需要的版本与构建时间，避免泄露依赖列表。
  pkg: { version },
  buildTimestamp,
};

/**
 * Return style entry points for Element Plus components used by the source tree.
 *
 * Returns:
 *     Existing `style/index` and `style/css` entries for referenced components.
 */
function elementPlusStyleIncludes(): string[] {
  const componentsDir = path.join(
    process.cwd(),
    "node_modules",
    "element-plus",
    "es",
    "components"
  );
  const sourceDir = path.join(__dirname, "src");
  try {
    const componentNames = new Set<string>();
    const sourceFiles = fs.readdirSync(sourceDir, { encoding: "utf-8", recursive: true });

    for (const sourceFile of sourceFiles) {
      if (!/\.(ts|vue)$/.test(sourceFile)) continue;

      const source = fs.readFileSync(path.join(sourceDir, sourceFile), "utf-8");
      for (const match of source.matchAll(/\bEl([A-Z][A-Za-z0-9]*)\b/g)) {
        if (!match[1]) continue;
        const componentName = match[1]
          .replace(/([a-z0-9])([A-Z])/g, "$1-$2")
          .replace(/([A-Z])([A-Z][a-z])/g, "$1-$2")
          .toLowerCase();
        componentNames.add(componentName);
      }
    }

    return [...componentNames].sort().flatMap((componentName) => {
      const styleDir = path.join(componentsDir, componentName, "style");
      if (!fs.existsSync(styleDir)) return [];
      return [
        `element-plus/es/components/${componentName}/style/index`,
        `element-plus/es/components/${componentName}/style/css`,
      ];
    });
  } catch {
    return [];
  }
}

export default ({ command, mode }: ConfigEnv) => {
  const root = process.cwd();
  const env = loadEnv(mode, root);
  const shouldMinify = command === "build" && mode !== "dev" && mode !== "development";

  return defineConfig({
    define: {
      __APP_VERSION__: JSON.stringify(env.VITE_VERSION),
      __APP_NAME__: JSON.stringify(env.VITE_APP_TITLE),
      __APP_INFO__: JSON.stringify(__APP_INFO__),
    },
    base: env.VITE_BASE_URL,
    server: {
      host: true,
      port: Number(env.VITE_PORT),
      open: true,
      proxy: env.VITE_APP_BASE_API
        ? {
            [env.VITE_APP_BASE_API]: {
              target: env.VITE_API_BASE_URL, // 代理目标地址：https://后端地址
              secure: false, // 请求是否https
              changeOrigin: true, // 是否跨域
              // rewrite: (path: string) => path.replace(new RegExp("^" + env.VITE_APP_BASE_API), ""),
            },
          }
        : undefined,
    },
    resolve: {
      alias: sourceAliases,
    },
    build: {
      target: "es2024",
      outDir: "dist",
      chunkSizeWarningLimit: 4000,
      minify: shouldMinify ? "terser" : false,
      terserOptions: shouldMinify
        ? {
            compress: {
              keep_infinity: true,
              drop_console: true,
              drop_debugger: true,
              pure_funcs: ["console.log", "console.info"],
            },
            format: {
              comments: false,
            },
          }
        : {},
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (id.includes("virtual:iconify-subset")) return "iconify-subset";
            if (id.includes("assets/map/world.json")) return "world-map";
            if (!id.includes("node_modules")) return;
            if (id.includes("@element-plus/icons-vue/dist/global")) return "ep-icons-all";
            if (id.includes("echarts") || id.includes("zrender")) return "echarts";
            if (id.includes("exceljs")) return "exceljs";
            if (id.includes("highlight.js") || id.includes("highlightjs")) return "highlight";
            if (id.includes("markdown-it")) return "markdown";
            if (
              id.includes("/vue/") ||
              id.includes("/@vue/") ||
              id.includes("vue-router") ||
              id.includes("pinia") ||
              id.includes("vue-i18n") ||
              id.includes("@intlify") ||
              id.includes("@vueuse")
            )
              return "vue-vendor";
            if (id.includes("axios") || id.includes("node_modules/qs/")) return "http-vendor";
            if (
              id.includes("element-plus/es/utils") ||
              id.includes("element-plus/es/hooks") ||
              id.includes("element-plus/es/tokens") ||
              id.includes("element-plus/es/constants") ||
              id.includes("element-plus/es/directives") ||
              id.includes("element-plus/es/locale") ||
              /element-plus\/es\/components\/(base|config-provider|icon|button|input|form|checkbox|loading|message|notification|scrollbar|popper|overlay|focus-trap|slot|roving-focus-group|collection|teleport)\//.test(
                id
              ) ||
              id.includes("@floating-ui") ||
              id.includes("@popperjs") ||
              id.includes("@ctrl/tinycolor") ||
              id.includes("async-validator") ||
              id.includes("@sxzz") ||
              id.includes("/dayjs/")
            )
              return "ep-core";
          },
          entryFileNames: "js/[name].[hash].js",
          chunkFileNames: "js/[name].[hash].js",
          assetFileNames: (assetInfo: { name?: string }) => {
            const name = assetInfo.name ?? "";
            const info = name.split(".");
            let extType = info[info.length - 1] ?? "assets";
            if (/\.(mp4|webm|ogg|mp3|wav|flac|aac)(\?.*)?$/i.test(name)) {
              extType = "media";
            } else if (/\.(png|jpe?g|gif|svg)(\?.*)?$/.test(name)) {
              extType = "img";
            } else if (/\.(woff2?|eot|ttf|otf)(\?.*)?$/i.test(name)) {
              extType = "fonts";
            }
            return `${extType}/[name].[hash].[ext]`;
          },
        },
      },
      dynamicImportVarsOptions: {
        warnOnError: true,
        exclude: [],
        include: ["src/views/**/*.vue"],
      },
    },
    plugins: [
      vue(),
      {
        name: "fastcore-version-manifest",
        generateBundle() {
          this.emitFile({
            type: "asset",
            fileName: "version.json",
            source: JSON.stringify(
              {
                version: env.VITE_VERSION || version,
                buildTimestamp,
              },
              null,
              2
            ),
          });
        },
      },
      vitePluginStart(),
      vitePluginIconifySubset(),
      tailwindcss(),
      AutoImport({
        imports: ["vue", "vue-router", "pinia", "@vueuse/core", "vue-i18n"],
        dts: "src/types/import/auto-imports.d.ts",
        resolvers: [ElementPlusResolver({ importStyle: "sass" })],
        eslintrc: {
          enabled: true,
          filepath: "./.auto-import.json",
          globalsPropValue: true,
        },
        vueTemplate: true,
      }),
      Components({
        dirs: ["src/components"],
        dts: "src/types/import/components.d.ts",
        resolvers: [ElementPlusResolver({ importStyle: "sass" })],
      }),
      ElementPlus({
        useSource: true,
      }),
      viteCompression({
        verbose: false,
        disable: false,
        algorithm: "gzip",
        ext: ".gz",
        threshold: 1024,
        compressionOptions: { level: 9 },
        deleteOriginFile: false,
      }),
      /** 仅开发服务启用：避免构建产物引入 DevTools 开销 */
      ...(command === "serve" ? [vueDevTools()] : []),
    ],
    optimizeDeps: {
      include: [
        "vue",
        "vue-router",
        "vue-i18n",
        "vue-json-pretty",
        "vue-draggable-plus",
        "element-plus",
        "@element-plus/icons-vue",
        "element-plus/es",
        "element-plus/es/locale/lang/en",
        "element-plus/es/locale/lang/zh-cn",
        "pinia",
        "axios",
        "@vueuse/core",
        "exceljs",
        "echarts/core",
        "echarts/renderers",
        "echarts/charts",
        "echarts/components",
        "nprogress",
        "qs",
        "@iconify/vue",
        "highlight.js/lib/core",
        "dompurify",
        "markdown-it",
        "mitt",
        "pinia-plugin-persistedstate",
        ...elementPlusStyleIncludes(),
      ],
    },
    css: {
      preprocessorOptions: {
        scss: {
          additionalData: `
            // Element Plus 主题色（@use with 直接改 common/var 模块默认值）。
            @use "@styles/element-plus/theme.scss" as *;
            // 业务工具 mixin 注入（供 src 内 SCSS 文件直接使用，无需手动引入）。
            @use "@styles/core/mixin.scss" as *;
          `,
        },
      },
      postcss: {
        plugins: [
          autoprefixer(),
          {
            postcssPlugin: "internal:charset-removal",
            AtRule: {
              charset: (atRule: { name: string; remove: () => void }) => {
                if (atRule.name === "charset") {
                  atRule.remove();
                }
              },
            },
          },
        ],
      },
    },
  });
};
