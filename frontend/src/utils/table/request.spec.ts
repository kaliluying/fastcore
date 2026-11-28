import { describe, expect, it, vi } from "vitest";
import { createSmartDebounce, defaultResponseAdapter } from "./request";

describe("createSmartDebounce", () => {
  it("resolves all callers when debounced execution completes", async () => {
    vi.useFakeTimers();
    const action = vi.fn().mockResolvedValue("done");
    const debounced = createSmartDebounce(action, 200);

    const p1 = debounced("first");
    const p2 = debounced("second");

    expect(action).not.toHaveBeenCalled();

    vi.advanceTimersByTime(250);
    const [r1, r2] = await Promise.all([p1, p2]);

    expect(r1).toBe("done");
    expect(r2).toBe("done");
    expect(action).toHaveBeenCalledTimes(1);
    expect(action).toHaveBeenCalledWith("second");

    vi.useRealTimers();
  });

  it("rejects all waiting callers when cancel is invoked", async () => {
    vi.useFakeTimers();
    const action = vi.fn().mockResolvedValue("done");
    const debounced = createSmartDebounce(action, 200);

    const p1 = debounced("arg");
    debounced.cancel();

    await expect(p1).rejects.toThrow("Debounce cancelled");
    expect(action).not.toHaveBeenCalled();

    vi.useRealTimers();
  });
});

describe("defaultResponseAdapter", () => {
  const pageResult = { items: [{ id: 1 }], total: 1, page_no: 1, page_size: 10, has_next: false };

  it("映射后端唯一的分页形状 PageResult", () => {
    expect(defaultResponseAdapter(pageResult)).toMatchObject({
      records: [{ id: 1 }],
      total: 1,
      current: 1,
      size: 10,
      has_next: false,
    });
  });

  it("支持 ApiResponse 包裹", () => {
    expect(defaultResponseAdapter({ code: 200, data: pageResult })).toMatchObject({ total: 1 });
  });

  it("从 Axios 响应逐层读取 data，每层只读取一次", () => {
    const readBody = vi.fn(() => ({ data: pageResult }));
    const response = {
      status: 200,
      config: {},
      get data() {
        return readBody();
      },
    };
    expect(defaultResponseAdapter(response)).toEqual(defaultResponseAdapter(pageResult));
    expect(readBody).toHaveBeenCalledTimes(1);
  });

  it("不再接受 records/current/size 等历史形状", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(
      defaultResponseAdapter({ records: [{ id: 1 }], total: 1, current: 1, size: 10 })
    ).toEqual({
      records: [],
      total: 0,
      current: 1,
      size: 10,
    });
    expect(error).toHaveBeenCalled();
    error.mockRestore();
  });
});
