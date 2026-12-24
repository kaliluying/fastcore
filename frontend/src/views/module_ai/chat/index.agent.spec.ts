import { defineComponent, ref } from "vue";
import { flushPromises, shallowMount, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HttpError } from "@/utils/http";
import ChatPage from "./index.vue";

const api = vi.hoisted(() => ({
  status: vi.fn(),
  create: vi.fn(),
  stream: vi.fn(),
  detail: vi.fn(),
  feedback: vi.fn(),
  decideAgentApproval: vi.fn(),
  streamAgentRun: vi.fn(),
  cancelAgentRun: vi.fn(),
  login: "test-login",
}));

vi.mock("@/api/module_ai/chat", () => ({
  default: {
    getRuntimeLogStatus: api.status,
    createSession: api.create,
    stream: api.stream,
    getSessionDetail: api.detail,
    decideAgentApproval: api.decideAgentApproval,
    streamAgentRun: api.streamAgentRun,
    cancelAgentRun: api.cancelAgentRun,
  },
}));
vi.mock("@/api/module_ai/quality", () => ({
  default: { feedbackList: api.feedback },
}));
vi.mock("@/utils/auth", () => ({ Auth: { getSessionKey: () => api.login } }));
vi.mock("@/api/module_ai/knowledge", () => ({
  default: { optionselect: vi.fn().mockResolvedValue({ data: { data: [] } }) },
}));
vi.mock("@vueuse/core", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@vueuse/core")>()),
  useMediaQuery: () => ref(false),
  useElementBounding: () => ({ top: ref(100) }),
  useWindowSize: () => ({ height: ref(1000) }),
}));

const Panel = defineComponent({ template: "<div><slot /></div>" });
let wrapper: VueWrapper;

function mountChat() {
  return shallowMount(ChatPage, {
    global: {
      stubs: {
        ElButton: defineComponent({
          emits: ["click"],
          template: "<button @click=\"$emit('click')\"><slot /></button>",
        }),
        ElSplitter: Panel,
        ElSplitterPanel: Panel,
        ElContainer: Panel,
        ElHeader: Panel,
        FaChatNavbar: Panel,
        ElMain: Panel,
        ElFooter: Panel,
        FaChatInput: defineComponent({
          name: "FaChatInput",
          props: ["disabled", "sending", "blockedReason"],
          template: "<div />",
          methods: { clearDraft() {} },
        }),
        FaSidebar: defineComponent({
          name: "FaSidebar",
          props: ["currentSessionId"],
          template: "<div />",
          methods: { loadSessions() {} },
        }),
        FaChatMessages: defineComponent({
          name: "FaChatMessages",
          props: ["messages"],
          template: "<div />",
          methods: { scrollToBottom() {} },
        }),
        FaSvgIcon: true,
        ElDrawer: Panel,
        ElDialog: Panel,
      },
    },
  });
}

beforeEach(async () => {
  vi.clearAllMocks();
  sessionStorage.clear();
  api.login = "test-login";
  api.status.mockResolvedValue({ data: { data: { can_query: true, enabled: true } } });
  api.feedback.mockResolvedValue({ data: { data: { items: [] } } });
  api.detail.mockResolvedValue({
    data: { success: true, data: { runs: [], has_pending_approval: false } },
  });
  api.stream.mockImplementation((_body, _signal, _onData, onOpen) => {
    onOpen();
    return new Promise(() => {});
  });
  api.decideAgentApproval.mockResolvedValue({
    data: { data: { approval_id: "ap-1", status: "executed", run_status: "pending" } },
  });
  api.streamAgentRun.mockImplementation((_runId, _afterSeq, _signal, onData) => {
    onData(
      JSON.stringify({
        type: "approval_resolved",
        agent_run_id: "agent-run-1",
        seq: 4,
        event_type: "approval_executed",
        status: "executed",
        data: { approval_id: "ap-1", status: "executed" },
      })
    );
    onData(
      JSON.stringify({
        type: "chunk",
        agent_run_id: "agent-run-1",
        model_call: 2,
        content: "分类已创建完成。",
      })
    );
    onData(
      JSON.stringify({
        type: "done",
        agent_run_id: "agent-run-1",
        session_id: "sess-write",
        run_id: "chat-run-1",
        status: "succeeded",
        result: "分类已创建完成。",
        last_seq: 5,
      })
    );
    return Promise.resolve();
  });
  api.cancelAgentRun.mockResolvedValue({
    data: { data: { run_id: "agent-run-1", status: "cancelled" } },
  });
  wrapper = mountChat();
  await flushPromises();
});

afterEach(() => {
  wrapper.unmount();
});

describe("unified inline chat agent approval & hydration", () => {
  it("locks input while awaiting approval, resumes stream after approve, and unlocks on completion", async () => {
    wrapper.getComponent({ name: "FaChatInput" }).vm.$emit("send", "帮我创建分类");
    await flushPromises();
    const sendCall = api.stream.mock.calls.at(-1)!;
    const reqId = sendCall[0].request_id;
    const onData = sendCall[2] as (data: string) => void;

    onData(
      JSON.stringify({
        type: "agent_run",
        request_id: reqId,
        agent_run_id: "agent-run-1",
        session_id: "sess-write",
        status: "running",
      })
    );
    onData(
      JSON.stringify({
        type: "approval_required",
        request_id: reqId,
        agent_run_id: "agent-run-1",
        seq: 3,
        message: "需要批准创建分类",
        data: {
          approval_id: "ap-1",
          tool: "demo_category_create",
          preview: { title: "创建分类", summary: "新建分类「测试」" },
        },
      })
    );
    onData(
      JSON.stringify({
        type: "done",
        request_id: reqId,
        agent_run_id: "agent-run-1",
        session_id: "sess-write",
        run_id: "chat-run-1",
        status: "awaiting_approval",
        last_seq: 3,
      })
    );
    await flushPromises();

    // 待审批态：输入框被锁定且同会话追问被拦截
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("blockedReason")).toContain(
      "待处理的写操作审批"
    );
    wrapper.getComponent({ name: "FaChatInput" }).vm.$emit("send", "同会话追问");
    await flushPromises();
    expect(api.stream).toHaveBeenCalledTimes(1);

    // 批准后自动续接 /api/v1/ai/chat/agent-runs/{run_id}/stream?after_seq=3
    const assistant = wrapper.getComponent({ name: "FaChatMessages" }).props("messages")[1];
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("decide-approval", assistant.id, "ap-1", "approve");
    await flushPromises();

    expect(api.decideAgentApproval).toHaveBeenCalledWith("agent-run-1", "ap-1", "approve");
    expect(api.streamAgentRun).toHaveBeenCalledWith(
      "agent-run-1",
      3,
      expect.any(AbortSignal),
      expect.any(Function)
    );
    const updated = wrapper.getComponent({ name: "FaChatMessages" }).props("messages")[1];
    expect(updated.content).toBe("分类已创建完成。");
    expect(updated.agentStatus).toBe("succeeded");
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("blockedReason")).toBe("");
  });

  it("marks approvalConflict on 4xx approve failure while allowing reject and cancel", async () => {
    api.detail.mockResolvedValueOnce({
      data: {
        success: true,
        data: {
          has_pending_approval: true,
          runs: [
            {
              run_id: "chat-r-9",
              agent_run_id: "agent-run-1",
              agent_status: "awaiting_approval",
              messages: [
                { role: "user", content: "修改分类" },
                {
                  role: "assistant",
                  content: "",
                  agent_run_id: "agent-run-1",
                  agent_status: "awaiting_approval",
                  agent_run: {
                    run_id: "agent-run-1",
                    goal: "修改分类",
                    status: "awaiting_approval",
                    created_at: "2026-12-25T10:00:00+08:00",
                    updated_at: "2026-12-25T10:00:01+08:00",
                    result: null,
                    error: null,
                    knowledge_base_ids: [],
                    use_runtime_logs: false,
                    model_calls: 1,
                    tool_calls: 0,
                    last_seq: 2,
                    citations: [],
                    events: [
                      {
                        seq: 2,
                        type: "approval_required",
                        message: "将修改分类名称",
                        data: {
                          approval_id: "ap-1",
                          tool: "demo_category_update",
                          preview: { title: "更新分类", summary: "名称改为新值" },
                        },
                        created_at: "2026-12-25T10:00:01+08:00",
                      },
                    ],
                  },
                },
              ],
            },
          ],
        },
      },
    });

    wrapper.getComponent({ name: "FaSidebar" }).vm.$emit("select-session", {
      id: "sess-restored",
      title: "待审批会话",
    });
    await flushPromises();

    // 切换会话恢复待审批卡片与输入锁定
    const restored = wrapper.getComponent({ name: "FaChatMessages" }).props("messages")[1];
    expect(restored.approvals).toHaveLength(1);
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("blockedReason")).toContain(
      "待处理的写操作审批"
    );

    // 批准返回 409：设置 approvalConflict=true，拒绝或取消仍可执行
    api.decideAgentApproval.mockRejectedValueOnce(
      new HttpError("数据在审批期间已变化", 1, { data: { status_code: 409 } })
    );
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("decide-approval", restored.id, "ap-1", "approve");
    await flushPromises();
    expect(restored.approvalConflict).toBe(true);
    expect(restored.approvalError).toContain("数据在审批期间已变化");

    // 取消任务后解锁输入框
    wrapper.getComponent({ name: "FaChatMessages" }).vm.$emit("cancel-agent-run", restored.id);
    await flushPromises();
    expect(api.cancelAgentRun).toHaveBeenCalledWith("agent-run-1");
    expect(restored.agentStatus).toBe("cancelled");
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("blockedReason")).toBe("");
  });
});
