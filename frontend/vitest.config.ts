import { defineConfig } from "vitest/config";
import vue from "@vitejs/plugin-vue";
import { sourceAliases } from "./build/sourceAliases.mjs";
import vitePluginIconifySubset from "./build/vitePluginIconifySubset.ts";
import pkg from "./package.json" with { type: "json" };
const { name, version } = pkg;

export default defineConfig({
  plugins: [vue(), vitePluginIconifySubset()],
  define: {
    __APP_VERSION__: JSON.stringify("test"),
    __APP_NAME__: JSON.stringify("test"),
    __APP_INFO__: JSON.stringify({ pkg: { name, version } }),
  },
  resolve: {
    alias: sourceAliases,
  },
  test: {
    globals: true,
    environment: "jsdom",
    include: ["src/**/*.{test,spec}.{ts,js}"],
  },
});
