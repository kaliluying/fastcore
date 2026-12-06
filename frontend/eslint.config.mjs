// ESLint 配置文件
import fs from "fs";
import path, { dirname } from "path";
import { fileURLToPath } from "url";

// 从 ESLint 插件中导入推荐配置
import pluginJs from "@eslint/js";
import pluginVue from "eslint-plugin-vue";
import globals from "globals";
import tseslint from "typescript-eslint";

// 使用 import.meta.url 获取当前模块的路径
const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);

// 读取 .auto-import.json 文件的内容，并将其解析为 JSON 对象
const autoImportConfig = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, ".auto-import.json"), "utf-8")
);

/**
 * 本地规则：localStorage/sessionStorage 的键名必须是常量，不能是字符串字面量。
 * 单独成规则是为了能升为 error；ESLint 同一规则在同一个文件上只能有一个级别。
 */
const noLiteralStorageKey = {
  meta: {
    type: "problem",
    messages: {
      literal:
        "存储键必须复用键名常量（src/utils/storage 的 StorageConfig 或 src/constants/storage-keys.ts）：散落的字符串字面量改名后不会同步，且可能与持久化配置冲突。",
    },
  },
  create(context) {
    const check = (node) => {
      const callee = node.callee;
      if (callee.type !== "MemberExpression") return;
      if (callee.property?.type !== "Identifier") return;
      if (!/^(get|set|remove)Item$/.test(callee.property.name)) return;
      const key = node.arguments[0];
      if (key?.type === "Literal" && typeof key.value === "string") {
        context.report({ node: key, messageId: "literal" });
      }
    };
    return { CallExpression: check };
  },
};

/**
 * 本地规则：禁止 as unknown as 双重断言。
 * 单独成规则是为了能升为 error；ESLint 同一规则在同一个文件上只能有一个级别。
 */
const noUnknownAssertion = {
  meta: {
    type: "problem",
    messages: {
      unknownAssertion:
        "禁止 as unknown as 双重断言：它绕过类型系统，通常是在掩盖真实契约不一致。请改用类型守卫、泛型约束，或修正上游类型声明。",
    },
  },
  create(context) {
    return {
      TSAsExpression(node) {
        if (node.typeAnnotation?.type === "TSUnknownKeyword") {
          context.report({ node, messageId: "unknownAssertion" });
        }
      },
    };
  },
};

export default [
  // 忽略文件（flat config 中 ignores 需在最前面）
  {
    ignores: [
      "**/node_modules/**",
      "**/dist/**",
      "public/**",
      ".vscode/**",
      "src/assets/**",
      "src/utils/console.ts",
      ".auto-import.json",
    ],
  },
  // 全局语言环境
  {
    languageOptions: {
      globals: {
        ...globals.browser,
        ...globals.node,
      },
    },
  },
  // 基础推荐配置
  pluginJs.configs.recommended,
  ...tseslint.configs.recommended,
  ...pluginVue.configs["flat/essential"],
  // 项目自定义规则
  {
    files: ["**/*.{js,mjs,cjs,ts,tsx,vue}"],
    languageOptions: {
      globals: {
        ...autoImportConfig.globals,
        // TypeScript 全局命名空间（global.d.ts 中声明的类型）
        Api: "readonly",
        OptionType: "readonly",
        ApiResponse: "readonly",
        UploadFilePath: "readonly",
        // unplugin-vue-components 自动注册的组件引用
        FaSearchBar: "readonly",
        FaSearchBarWithAudit: "readonly",
        FaForm: "readonly",
      },
    },
    rules: {
      "no-var": "error",
      "no-multiple-empty-lines": ["warn", { max: 1 }],
      "no-unexpected-multiline": "error",
      "@typescript-eslint/no-explicit-any": "off",
      "vue/multi-word-component-names": "off",
      // Prettier 负责格式化，ESLint 只关注代码质量
    },
  },
  // 反模式规则：拦截 agent 反复出现、且能确定性识别的绕过写法。
  // 用 no-restricted-syntax 自定义提示，让报错直接说明「为什么禁 + 怎么改」。
  {
    files: ["src/**/*.{js,mjs,cjs,ts,tsx,vue}"],
    ignores: ["**/*.spec.ts", "**/*.d.ts", "src/**/__tests__/**"],
    rules: {
      "no-restricted-syntax": [
        "error",
        {
          selector: "TSAnyKeyword",
          message:
            "禁止 any：它会关闭类型检查，把错误推迟到运行时。请改用具体类型；来源确实未知时用 unknown，并在使用处收窄。",
        },
      ],
      // 类型导入写成值导入会被架构测试误判为模块边，也可能引入运行期循环依赖。
      "@typescript-eslint/consistent-type-imports": [
        "error",
        { prefer: "type-imports", fixStyle: "separate-type-imports" },
      ],
    },
  },
  // 存储键字面量 + as unknown as 双重断言：单独成规则并升为 error，阻断反模式写法。
  {
    files: ["src/**/*.{js,mjs,cjs,ts,tsx,vue}"],
    ignores: ["**/*.spec.ts", "**/*.d.ts", "src/**/__tests__/**"],
    plugins: {
      local: {
        rules: {
          "no-literal-storage-key": noLiteralStorageKey,
          "no-unknown-assertion": noUnknownAssertion,
        },
      },
    },
    rules: {
      "local/no-literal-storage-key": "error",
      "local/no-unknown-assertion": "error",
    },
  },
  // v-html 会注入原始 HTML：只有经 DOMPurify 清洗或来自可信静态资源才能使用；
  // 确需使用时写 eslint-disable 并注明理由，不要直接渲染用户输入。
  {
    files: ["src/**/*.vue"],
    rules: { "vue/no-v-html": "error" },
  },
  // Vue 文件：使用 TypeScript parser
  {
    files: ["**/*.vue"],
    languageOptions: {
      parserOptions: { parser: tseslint.parser },
    },
  },
  // .d.ts 声明文件：放宽规则
  {
    files: ["**/*.d.ts"],
    rules: {
      "@typescript-eslint/no-empty-object-type": "off",
    },
  },
];
