import { mount } from "@vue/test-utils";
import { AxiosHeaders } from "axios";
import { defineComponent } from "vue";
import { expect, expectTypeOf, it, vi } from "vitest";
import type { UserAPI, UserInfo } from "@/api/module_system/user";
import { useTable, type UseTableConfig } from "./useTable";

it("infers rows without unwrapping the custom adapter's input type", () => {
  type UserTable = ReturnType<typeof useTable<typeof UserAPI.listUser>>;
  expectTypeOf<UserTable["data"]["value"][number]>().toEqualTypeOf<UserInfo>();
  type Transform = NonNullable<UseTableConfig<typeof UserAPI.listUser>["transform"]>;
  expectTypeOf<NonNullable<Transform["responseAdapter"]>>()
    .parameter(0)
    .toEqualTypeOf<Awaited<ReturnType<typeof UserAPI.listUser>>>();
});

it("passes the original HTTP response to a custom table adapter", async () => {
  const page = { items: [{ id: 7 }], total: 1, page_no: 1, page_size: 10, has_next: false };
  const response = {
    data: { data: page, code: 0, success: true, msg: "", status_code: 200 },
    status: 200,
    statusText: "OK",
    headers: {},
    config: { headers: new AxiosHeaders() },
  };
  const apiFn = async () => response;
  const adapter = vi.fn((raw: typeof response) => ({
    records: raw.data.data.items,
    total: raw.data.data.total,
  }));
  const wrapper = mount(
    defineComponent({
      setup() {
        return {
          table: useTable({
            core: { apiFn, immediate: false },
            transform: { responseAdapter: adapter },
          }),
        };
      },
      render: () => null,
    })
  );
  try {
    expect(await wrapper.vm.table.fetchData()).toMatchObject({ records: page.items, total: 1 });
    expect(adapter).toHaveBeenCalledWith(response);
  } finally {
    wrapper.unmount();
  }
});
