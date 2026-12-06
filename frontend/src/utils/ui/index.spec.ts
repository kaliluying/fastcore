import { describe, expect, it } from "vitest";
import * as colors from "./colors";
import * as ui from "./index";

// index 用 export * 转出 colors；一旦本地再声明同名导出，星号导出会被静默遮蔽，
// 调用方换个 import 路径就拿到另一个签名的函数（例如 isDark 参数消失）。
describe("ui barrel", () => {
  it("re-exports colors without shadowing", () => {
    for (const [name, value] of Object.entries(colors)) {
      expect(ui[name as keyof typeof ui], name).toBe(value);
    }
  });
});
