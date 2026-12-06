import { describe, expect, it } from "vitest";
import * as colors from "./colors";
import * as ui from "./index";

describe("ui barrel 导出", () => {
  it("colors 的每个导出在 index 中保持同一引用，防止同名导出静默遮蔽", () => {
    for (const [name, value] of Object.entries(colors)) {
      expect(ui[name as keyof typeof ui], name).toBe(value);
    }
  });
});
