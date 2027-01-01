import { defineComponent } from "vue";
import { flushPromises, shallowMount } from "@vue/test-utils";
import { beforeEach, expect, it, vi } from "vitest";
import FaAnswerFeedback from "./FaAnswerFeedback.vue";

const api = vi.hoisted(() => ({ feedback: vi.fn() }));
vi.mock("@/api/module_ai/quality", () => ({ default: api }));
const button = defineComponent({
  props: ["disabled"],
  emits: ["click"],
  template: "<button :disabled='disabled' @click=\"$emit('click')\"><slot /></button>",
});
const dialog = defineComponent({
  props: ["modelValue"],
  template: "<div v-if='modelValue'><slot /><slot name='footer' /></div>",
});
const mountFeedback = () =>
  shallowMount(FaAnswerFeedback, {
    props: { sessionId: "session", runId: "answer" },
    global: { stubs: { ElButton: button, ElDialog: dialog, ElInput: true } },
  });

beforeEach(() => vi.resetAllMocks());

it("sends the persistent answer identity once while saving", async () => {
  let done!: () => void;
  api.feedback.mockReturnValue(
    new Promise<void>((resolve) => {
      done = resolve;
    })
  );
  const wrapper = mountFeedback();
  await wrapper.findAll("button")[0]!.trigger("click");
  await wrapper.findAll("button")[0]!.trigger("click");
  expect(api.feedback).toHaveBeenCalledTimes(1);
  expect(api.feedback).toHaveBeenCalledWith({
    session_id: "session",
    run_id: "answer",
    rating: "helpful",
    comment: "",
  });
  done();
  await flushPromises();
  expect(wrapper.text()).toContain("已反馈");
  wrapper.unmount();
});

it("retains the dialog and explanation after failed feedback", async () => {
  api.feedback.mockRejectedValue(new Error("offline"));
  const wrapper = mountFeedback();
  await wrapper.findAll("button")[1]!.trigger("click");
  wrapper.findComponent({ name: "ElInput" }).vm.$emit("update:modelValue", "来源不正确");
  await wrapper
    .findAll("button")
    .find((item) => item.text() === "保存反馈")!
    .trigger("click");
  await flushPromises();
  expect(wrapper.get('[role="alert"]').text()).toContain("内容已保留");
  expect(wrapper.findComponent({ name: "ElInput" }).attributes("modelvalue")).toBe("来源不正确");
  wrapper.unmount();
});

it("shows inline alert without opening the issue dialog when helpful fails", async () => {
  api.feedback.mockRejectedValue(new Error("offline"));
  const wrapper = mountFeedback();
  await wrapper.findAll("button")[0]!.trigger("click");
  await flushPromises();
  expect(wrapper.get('[role="alert"]').text()).toContain("保存失败");
  expect(wrapper.findComponent({ name: "ElInput" }).exists()).toBe(false);
  wrapper.unmount();
});

it("submits incorrect rating with comment after previously voting helpful", async () => {
  api.feedback.mockResolvedValue(undefined);
  const wrapper = mountFeedback();
  await wrapper.findAll("button")[0]!.trigger("click");
  await flushPromises();

  await wrapper.findAll("button")[1]!.trigger("click");
  wrapper.findComponent({ name: "ElInput" }).vm.$emit("update:modelValue", "答案存在错误");
  await wrapper
    .findAll("button")
    .find((item) => item.text() === "保存反馈")!
    .trigger("click");
  await flushPromises();

  expect(api.feedback).toHaveBeenLastCalledWith({
    session_id: "session",
    run_id: "answer",
    rating: "incorrect",
    comment: "答案存在错误",
  });
  expect(wrapper.findAll("button")[1]!.classes()).toContain("is-active-incorrect");
  wrapper.unmount();
});

it("renders feedback action buttons with icons and active helpful state", async () => {
  api.feedback.mockResolvedValue(undefined);
  const wrapper = mountFeedback();
  const buttons = wrapper.findAll("button");
  expect(buttons).toHaveLength(2);
  expect(buttons[0]!.classes()).toContain("feedback-btn");
  expect(buttons[1]!.classes()).toContain("feedback-btn");
  expect(buttons[0]!.findComponent({ name: "FaSvgIcon" }).props("icon")).toBe("ri:thumb-up-line");
  expect(buttons[1]!.findComponent({ name: "FaSvgIcon" }).props("icon")).toBe("ri:flag-line");

  await buttons[0]!.trigger("click");
  await flushPromises();
  expect(buttons[0]!.classes()).toContain("is-active-helpful");
  expect(buttons[0]!.findComponent({ name: "FaSvgIcon" }).props("icon")).toBe("ri:thumb-up-fill");
  wrapper.unmount();
});

it("updates comment draft when initialComment prop changes", async () => {
  const wrapper = mountFeedback();
  await wrapper.setProps({ initialComment: "初始问题说明" });
  await wrapper.findAll("button")[1]!.trigger("click");
  expect(wrapper.findComponent({ name: "ElInput" }).attributes("modelvalue")).toBe("初始问题说明");
  wrapper.unmount();
});
