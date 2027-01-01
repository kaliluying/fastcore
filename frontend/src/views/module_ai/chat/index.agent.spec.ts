import { defineComponent, ref } from "vue";
import { flushPromises, shallowMount, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ElMessage } from "element-plus";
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

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
}

function pendingApprovalDetail(sessionId: string, runId: string, approvalId: string) {
  return {
    data: {
      success: true,
      data: {
        has_pending_approval: true,
        runs: [
          {
            run_id: `chat-${sessionId}`,
            agent_run_id: runId,
            agent_status: "awaiting_approval",
            messages: [
              { role: "user", content: `${sessionId} 的问题` },
              {
                role: "assistant",
                content: "",
                agent_run_id: runId,
                agent_status: "awaiting_approval",
                agent_run: {
                  run_id: runId,
                  goal: `${sessionId} 的问题`,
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
                      message: "需要批准写操作",
                      data: {
                        approval_id: approvalId,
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
  };
}

function normalDetail(sessionId: string, hasPendingApproval = false) {
  return {
    data: {
      success: true,
      data: {
        has_pending_approval: hasPendingApproval,
        runs: [
          {
            run_id: `chat-${sessionId}`,
            messages: [
              { role: "user", content: `${sessionId} 的问题` },
              { role: "assistant", content: `${sessionId} 的回答` },
            ],
          },
        ],
      },
    },
  };
}

async function selectSession(sessionId: string) {
  wrapper.getComponent({ name: "FaSidebar" }).vm.$emit("select-session", {
    id: sessionId,
    title: sessionId,
  });
  await flushPromises();
}

function currentMessages() {
  return wrapper.getComponent({ name: "FaChatMessages" }).props("messages") as Array<{
    id: string;
    content: string;
    agentStatus?: string;
    approvalError?: string;
    approvalConflict?: boolean;
    agentAccessDenied?: boolean;
    agentAccessDeniedReason?: string;
    citations?: unknown[];
  }>;
}

describe("chat turn state across session switches", () => {
  it("ignores a late successful approval decision after switching sessions", async () => {
    api.detail.mockImplementation((sessionId: string) =>
      Promise.resolve(
        sessionId === "sess-a"
          ? pendingApprovalDetail("sess-a", "run-a", "ap-a")
          : normalDetail("sess-b")
      )
    );
    await selectSession("sess-a");
    const approvalMessage = currentMessages()[1]!;
    const decision = deferred<unknown>();
    api.decideAgentApproval.mockReturnValueOnce(decision.promise);
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("decide-approval", approvalMessage.id, "ap-a", "approve");
    await flushPromises();
    expect(api.decideAgentApproval).toHaveBeenCalledWith("run-a", "ap-a", "approve");

    await selectSession("sess-b");
    decision.resolve({ data: { data: { approval_id: "ap-a", status: "executed" } } });
    await flushPromises();

    expect(api.streamAgentRun).not.toHaveBeenCalled();
    expect(wrapper.getComponent({ name: "FaSidebar" }).props("currentSessionId")).toBe("sess-b");
    expect(currentMessages().map((message) => message.content)).toEqual([
      "sess-b 的问题",
      "sess-b 的回答",
    ]);
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("blockedReason")).toBe("");
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("sending")).toBe(false);
    expect(approvalMessage.agentStatus).toBe("awaiting_approval");
  });

  it("keeps an in-flight approval result when switching away fails", async () => {
    const errorToast = vi.spyOn(ElMessage, "error").mockImplementation(() => ({}) as never);
    try {
      const detailB = deferred<unknown>();
      api.detail.mockImplementation((sessionId: string) => {
        if (sessionId === "sess-a")
          return Promise.resolve(pendingApprovalDetail("sess-a", "run-a", "ap-a"));
        if (sessionId === "sess-b") return detailB.promise;
        return Promise.resolve(normalDetail(sessionId));
      });
      api.streamAgentRun.mockImplementationOnce(
        (
          runId: string,
          _afterSeq: number,
          _signal: AbortSignal,
          onData: (data: string) => void
        ) => {
          onData(
            JSON.stringify({
              type: "chunk",
              agent_run_id: runId,
              model_call: 2,
              content: "A审批后结果",
            })
          );
          onData(
            JSON.stringify({
              type: "done",
              agent_run_id: runId,
              session_id: "sess-a",
              status: "succeeded",
              result: "A审批后结果",
              last_seq: 5,
            })
          );
          return Promise.resolve();
        }
      );

      await selectSession("sess-a");
      const approvalMessage = currentMessages()[1]!;
      const decision = deferred<unknown>();
      api.decideAgentApproval.mockReturnValueOnce(decision.promise);
      wrapper
        .getComponent({ name: "FaChatMessages" })
        .vm.$emit("decide-approval", approvalMessage.id, "ap-a", "approve");
      await flushPromises();

      wrapper.getComponent({ name: "FaSidebar" }).vm.$emit("select-session", {
        id: "sess-b",
        title: "sess-b",
      });
      await flushPromises();
      detailB.reject(new Error("详情失败"));
      await flushPromises();
      expect(wrapper.getComponent({ name: "FaSidebar" }).props("currentSessionId")).toBe("sess-a");

      decision.resolve({ data: { data: { approval_id: "ap-a", status: "executed" } } });
      await flushPromises();

      expect(api.decideAgentApproval).toHaveBeenCalledWith("run-a", "ap-a", "approve");
      expect(api.streamAgentRun).toHaveBeenCalledWith(
        "run-a",
        2,
        expect.any(AbortSignal),
        expect.any(Function)
      );
      expect(wrapper.getComponent({ name: "FaSidebar" }).props("currentSessionId")).toBe("sess-a");
      expect(currentMessages()[1]!.content).toBe("A审批后结果");
      expect(currentMessages()[1]!.agentStatus).toBe("succeeded");
      expect(wrapper.getComponent({ name: "FaChatInput" }).props("sending")).toBe(false);
      expect(errorToast).toHaveBeenCalled();
    } finally {
      errorToast.mockRestore();
    }
  });

  it.each(["sess-b", "sess-c"])("detaches a resume when %s replaces messages", async (target) => {
    const detailB = deferred<unknown>();
    const detailC = deferred<unknown>();
    api.detail.mockImplementation((sessionId: string) => {
      if (sessionId === "sess-a")
        return Promise.resolve(pendingApprovalDetail("sess-a", "run-a", "ap-a"));
      return sessionId === "sess-b" ? detailB.promise : detailC.promise;
    });
    let resumeSignal: AbortSignal | undefined;
    let resumeOnData: ((data: string) => void) | undefined;
    api.streamAgentRun.mockImplementationOnce(
      (_runId: string, _afterSeq: number, signal: AbortSignal, onData: (data: string) => void) => {
        resumeSignal = signal;
        resumeOnData = onData;
        return new Promise(() => {});
      }
    );

    await selectSession("sess-a");
    const decision = deferred<unknown>();
    api.decideAgentApproval.mockReturnValueOnce(decision.promise);
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("decide-approval", currentMessages()[1]!.id, "ap-a", "approve");
    await flushPromises();

    wrapper.getComponent({ name: "FaSidebar" }).vm.$emit("select-session", {
      id: "sess-b",
      title: "sess-b",
    });
    await flushPromises();
    decision.resolve({ data: { data: { approval_id: "ap-a", status: "executed" } } });
    await flushPromises();
    expect(resumeOnData).toBeTypeOf("function");
    expect(resumeSignal?.aborted).toBe(false);

    if (target === "sess-c") {
      wrapper.getComponent({ name: "FaSidebar" }).vm.$emit("select-session", {
        id: "sess-c",
        title: "sess-c",
      });
      await flushPromises();
      expect(api.cancelAgentRun).not.toHaveBeenCalled();
      expect(resumeSignal?.aborted).toBe(false);
      detailC.resolve(normalDetail("sess-c"));
    }
    detailB.resolve(normalDetail("sess-b"));
    await flushPromises();

    expect(wrapper.getComponent({ name: "FaSidebar" }).props("currentSessionId")).toBe(target);
    expect(resumeSignal?.aborted).toBe(true);
    expect(api.cancelAgentRun).not.toHaveBeenCalled();
    resumeOnData!(
      JSON.stringify({ type: "chunk", agent_run_id: "run-a", model_call: 2, content: "A迟到内容" })
    );
    resumeOnData!(
      JSON.stringify({
        type: "done",
        agent_run_id: "run-a",
        session_id: "sess-a",
        status: "succeeded",
        result: "A迟到结果",
        last_seq: 9,
      })
    );
    await flushPromises();

    expect(currentMessages().map((message) => message.content)).toEqual([
      `${target} 的问题`,
      `${target} 的回答`,
    ]);
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("sending")).toBe(false);
  });

  it("ignores a late failed approval decision after switching sessions", async () => {
    api.detail.mockImplementation((sessionId: string) =>
      Promise.resolve(
        sessionId === "sess-a"
          ? pendingApprovalDetail("sess-a", "run-a", "ap-a")
          : normalDetail("sess-b")
      )
    );
    await selectSession("sess-a");
    const approvalMessage = currentMessages()[1]!;
    const decision = deferred<unknown>();
    api.decideAgentApproval.mockReturnValueOnce(decision.promise);
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("decide-approval", approvalMessage.id, "ap-a", "approve");
    await flushPromises();

    await selectSession("sess-b");
    decision.reject(new Error("审批失败"));
    await flushPromises();

    expect(api.streamAgentRun).not.toHaveBeenCalled();
    expect(wrapper.getComponent({ name: "FaSidebar" }).props("currentSessionId")).toBe("sess-b");
    expect(currentMessages().map((message) => message.content)).toEqual([
      "sess-b 的问题",
      "sess-b 的回答",
    ]);
    expect(approvalMessage.approvalError).toBeUndefined();
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("sending")).toBe(false);
  });

  it("keeps the newly selected session pending lock when a late cancel succeeds", async () => {
    api.detail.mockImplementation((sessionId: string) =>
      Promise.resolve(
        sessionId === "sess-a"
          ? pendingApprovalDetail("sess-a", "run-a", "ap-a")
          : normalDetail("sess-b", true)
      )
    );
    await selectSession("sess-a");
    const approvalMessage = currentMessages()[1]!;
    const cancel = deferred<unknown>();
    api.cancelAgentRun.mockReturnValueOnce(cancel.promise);
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("cancel-agent-run", approvalMessage.id);
    await flushPromises();
    expect(api.cancelAgentRun).toHaveBeenCalledWith("run-a");

    await selectSession("sess-b");
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("blockedReason")).not.toBe("");
    cancel.resolve({ data: { data: { run_id: "run-a", status: "cancelled" } } });
    await flushPromises();

    expect(wrapper.getComponent({ name: "FaSidebar" }).props("currentSessionId")).toBe("sess-b");
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("blockedReason")).not.toBe("");
    expect(approvalMessage.agentStatus).toBe("awaiting_approval");
  });

  it("keeps the newly selected session unaffected when a late cancel fails", async () => {
    const errorToast = vi.spyOn(ElMessage, "error").mockImplementation(() => ({}) as never);
    try {
      api.detail.mockImplementation((sessionId: string) =>
        Promise.resolve(
          sessionId === "sess-a"
            ? pendingApprovalDetail("sess-a", "run-a", "ap-a")
            : normalDetail("sess-b", true)
        )
      );
      await selectSession("sess-a");
      const approvalMessage = currentMessages()[1]!;
      const cancel = deferred<unknown>();
      api.cancelAgentRun.mockReturnValueOnce(cancel.promise);
      wrapper
        .getComponent({ name: "FaChatMessages" })
        .vm.$emit("cancel-agent-run", approvalMessage.id);
      await flushPromises();

      await selectSession("sess-b");
      errorToast.mockClear();
      cancel.reject(new Error("取消失败"));
      await flushPromises();

      expect(errorToast).not.toHaveBeenCalled();
      expect(wrapper.getComponent({ name: "FaSidebar" }).props("currentSessionId")).toBe("sess-b");
      expect(wrapper.getComponent({ name: "FaChatInput" }).props("blockedReason")).not.toBe("");
    } finally {
      errorToast.mockRestore();
    }
  });

  it("ignores stale resume stream frames and done from another session", async () => {
    api.detail.mockImplementation((sessionId: string) =>
      Promise.resolve(
        sessionId === "sess-a"
          ? pendingApprovalDetail("sess-a", "run-a", "ap-a")
          : pendingApprovalDetail("sess-b", "run-b", "ap-b")
      )
    );
    const streams: Record<string, (data: string) => void> = {};
    api.streamAgentRun.mockImplementation(
      (runId: string, _afterSeq: number, _signal: AbortSignal, onData: (data: string) => void) => {
        streams[runId] = onData;
        return new Promise(() => {});
      }
    );

    await selectSession("sess-a");
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("decide-approval", currentMessages()[1]!.id, "ap-a", "approve");
    await flushPromises();
    await selectSession("sess-b");
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("decide-approval", currentMessages()[1]!.id, "ap-b", "approve");
    await flushPromises();
    expect(streams["run-a"]).toBeTypeOf("function");
    expect(streams["run-b"]).toBeTypeOf("function");

    streams["run-a"]!(
      JSON.stringify({ type: "chunk", agent_run_id: "run-a", model_call: 2, content: "A迟到内容" })
    );
    streams["run-a"]!(
      JSON.stringify({
        type: "done",
        agent_run_id: "run-a",
        session_id: "sess-a",
        status: "succeeded",
        result: "A迟到结果",
        last_seq: 9,
      })
    );
    await flushPromises();

    expect(wrapper.getComponent({ name: "FaSidebar" }).props("currentSessionId")).toBe("sess-b");
    expect(currentMessages()[1]!.content).toBe("");
    expect(currentMessages()[1]!.agentStatus).toBe("running");
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("sending")).toBe(true);

    streams["run-b"]!(
      JSON.stringify({ type: "chunk", agent_run_id: "run-b", model_call: 2, content: "B结果" })
    );
    streams["run-b"]!(
      JSON.stringify({
        type: "done",
        agent_run_id: "run-b",
        session_id: "sess-b",
        status: "succeeded",
        result: "B结果",
        last_seq: 5,
      })
    );
    await flushPromises();
    expect(currentMessages()[1]!.content).toBe("B结果");
    expect(currentMessages()[1]!.agentStatus).toBe("succeeded");
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("sending")).toBe(false);
  });

  it("ignores stale resume stream errors from another session", async () => {
    api.detail.mockImplementation((sessionId: string) =>
      Promise.resolve(
        sessionId === "sess-a"
          ? pendingApprovalDetail("sess-a", "run-a", "ap-a")
          : pendingApprovalDetail("sess-b", "run-b", "ap-b")
      )
    );
    const streams: Record<string, (data: string) => void> = {};
    api.streamAgentRun.mockImplementation(
      (runId: string, _afterSeq: number, _signal: AbortSignal, onData: (data: string) => void) => {
        streams[runId] = onData;
        return new Promise(() => {});
      }
    );

    await selectSession("sess-a");
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("decide-approval", currentMessages()[1]!.id, "ap-a", "approve");
    await flushPromises();
    await selectSession("sess-b");
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("decide-approval", currentMessages()[1]!.id, "ap-b", "approve");
    await flushPromises();

    streams["run-a"]!(
      JSON.stringify({ type: "error", agent_run_id: "run-a", message: "A迟到错误" })
    );
    await flushPromises();

    expect(wrapper.getComponent({ name: "FaSidebar" }).props("currentSessionId")).toBe("sess-b");
    expect(currentMessages()[1]!.content).toBe("");
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("sending")).toBe(true);
    expect(wrapper.find(".request-progress").exists()).toBe(true);

    streams["run-b"]!(
      JSON.stringify({
        type: "done",
        agent_run_id: "run-b",
        session_id: "sess-b",
        status: "succeeded",
        result: "B结果",
        last_seq: 5,
      })
    );
    await flushPromises();
    expect(currentMessages()[1]!.content).toBe("B结果");
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("sending")).toBe(false);
  });

  it("continues the stream after rejecting an approval", async () => {
    api.detail.mockResolvedValue(pendingApprovalDetail("sess-a", "run-a", "ap-a"));
    api.streamAgentRun.mockImplementationOnce(
      (_runId: string, _afterSeq: number, _signal: AbortSignal, onData: (data: string) => void) => {
        onData(
          JSON.stringify({
            type: "approval_resolved",
            agent_run_id: "run-a",
            seq: 3,
            event_type: "approval_rejected",
            status: "rejected",
            data: { approval_id: "ap-a", status: "rejected" },
          })
        );
        onData(
          JSON.stringify({
            type: "done",
            agent_run_id: "run-a",
            session_id: "sess-a",
            status: "succeeded",
            result: "已拒绝执行写操作。",
            last_seq: 4,
          })
        );
        return Promise.resolve();
      }
    );
    await selectSession("sess-a");
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("decide-approval", currentMessages()[1]!.id, "ap-a", "reject");
    await flushPromises();

    expect(api.decideAgentApproval).toHaveBeenCalledWith("run-a", "ap-a", "reject");
    expect(api.streamAgentRun).toHaveBeenCalledWith(
      "run-a",
      2,
      expect.any(AbortSignal),
      expect.any(Function)
    );
    expect(currentMessages()[1]!.content).toBe("已拒绝执行写操作。");
    expect(currentMessages()[1]!.agentStatus).toBe("succeeded");
    expect(wrapper.getComponent({ name: "FaChatInput" }).props("blockedReason")).toBe("");
  });

  it("keeps revoked historical runs stripped on page restore", async () => {
    api.detail.mockResolvedValueOnce({
      data: {
        success: true,
        data: {
          has_pending_approval: false,
          runs: [
            {
              run_id: "chat-revoked",
              messages: [
                { role: "user", content: "查询日志" },
                {
                  role: "assistant",
                  content: "历史日志内容",
                  citations: [{ title: "fastcore.log" }],
                  agent_run: {
                    run_id: "run-revoked",
                    goal: "查询日志",
                    status: "succeeded",
                    created_at: "2026-12-25T10:00:00+08:00",
                    updated_at: "2026-12-25T10:00:01+08:00",
                    result: "历史日志内容",
                    error: null,
                    knowledge_base_ids: [],
                    use_runtime_logs: true,
                    model_calls: 1,
                    tool_calls: 1,
                    last_seq: 3,
                    citations: [{ title: "fastcore.log" }],
                    events: [],
                    access_denied: true,
                    access_denied_reason: "仅超级管理员可查看含运行日志的诊断记录",
                  },
                },
              ],
            },
          ],
        },
      },
    });
    await selectSession("sess-revoked");
    const assistant = currentMessages()[1]!;
    expect(assistant.agentAccessDenied).toBe(true);
    expect(assistant.agentAccessDeniedReason).toBe("仅超级管理员可查看含运行日志的诊断记录");
    expect(assistant.content).toBe("");
    expect(assistant.citations).toEqual([]);
  });

  it("auto-resumes a running agent run when restoring a session", async () => {
    api.detail.mockResolvedValueOnce({
      data: {
        success: true,
        data: {
          has_pending_approval: false,
          runs: [
            {
              run_id: "chat-live",
              messages: [
                { role: "user", content: "排查故障" },
                {
                  role: "assistant",
                  content: "",
                  agent_run: {
                    run_id: "run-live-1",
                    goal: "排查故障",
                    status: "running",
                    created_at: "2026-12-25T10:00:00+08:00",
                    updated_at: "2026-12-25T10:00:01+08:00",
                    result: null,
                    error: null,
                    knowledge_base_ids: [],
                    use_runtime_logs: false,
                    model_calls: 1,
                    tool_calls: 1,
                    last_seq: 4,
                    citations: [],
                    events: [],
                  },
                },
              ],
            },
          ],
        },
      },
    });
    api.streamAgentRun.mockImplementationOnce(() => new Promise(() => {}));
    await selectSession("sess-live");
    expect(api.streamAgentRun).toHaveBeenCalledWith(
      "run-live-1",
      4,
      expect.any(AbortSignal),
      expect.any(Function)
    );
  });

  it("keeps running status and reports error when stop cancellation fails", async () => {
    const errorSpy = vi.spyOn(ElMessage, "error").mockImplementation(() => ({}) as never);
    api.stream.mockImplementationOnce(
      async (_body: unknown, _signal: AbortSignal, onData: (data: string) => void) => {
        onData(
          JSON.stringify({
            type: "agent_run",
            request_id: (_body as { request_id: string }).request_id,
            agent_run_id: "run-stop-fail",
            status: "running",
          })
        );
        await new Promise(() => {});
      }
    );
    api.cancelAgentRun.mockRejectedValueOnce(new Error("offline"));

    wrapper.getComponent({ name: "FaChatInput" }).vm.$emit("send", "执行中任务");
    await flushPromises();
    wrapper.getComponent({ name: "FaChatInput" }).vm.$emit("stop");
    await flushPromises();

    expect(api.cancelAgentRun).toHaveBeenCalledWith("run-stop-fail");
    expect(currentMessages()[1]!.agentStatus).toBe("running");
    expect(errorSpy).toHaveBeenCalled();
    errorSpy.mockRestore();
  });

  it("falls back to HttpError.code for approvalConflict when body lacks status_code", async () => {
    api.detail.mockResolvedValueOnce({
      data: {
        success: true,
        data: {
          has_pending_approval: true,
          runs: [
            {
              run_id: "chat-409",
              messages: [
                { role: "user", content: "写操作" },
                {
                  role: "assistant",
                  content: "",
                  agent_run: {
                    run_id: "run-409",
                    goal: "写操作",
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
                        message: "确认",
                        data: { approval_id: "ap-409", tool: "demo_write", preview: {} },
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
    api.decideAgentApproval.mockRejectedValueOnce(new HttpError("冲突", 409, {}));
    await selectSession("sess-409");
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("decide-approval", currentMessages()[1]!.id, "ap-409", "approve");
    await flushPromises();
    expect(currentMessages()[1]!.approvalConflict).toBe(true);
  });

  it("renders FaRuntimeLogReport from tool_completed for superuser and hides it when log status is hidden", async () => {
    api.detail.mockResolvedValueOnce({
      data: {
        success: true,
        data: {
          has_pending_approval: false,
          runs: [
            {
              run_id: "chat-log-card",
              contains_runtime_logs: true,
              messages: [
                { role: "user", content: "排查报错" },
                {
                  role: "assistant",
                  content: "发现报错",
                  agent_run: {
                    run_id: "run-log-card",
                    goal: "排查报错",
                    status: "succeeded",
                    created_at: "2027-01-01T18:00:00+08:00",
                    updated_at: "2027-01-01T18:00:01+08:00",
                    result: "发现报错",
                    error: null,
                    knowledge_base_ids: [],
                    use_runtime_logs: true,
                    model_calls: 2,
                    tool_calls: 1,
                    last_seq: 3,
                    citations: [],
                    events: [
                      {
                        seq: 2,
                        type: "tool_completed",
                        message: "匹配 5 条",
                        created_at: "2027-01-01T18:00:00+08:00",
                        data: {
                          name: "query_runtime_logs",
                          call_id: "c-log",
                          attempt: 1,
                          returned_count: 2,
                          citations: [],
                          log_report: {
                            start_time: "2027-01-01T17:00:00",
                            end_time: "2027-01-01T18:00:00",
                            matched_count: 5,
                            returned_count: 2,
                            truncated: false,
                            notice: "仅本实例",
                            scanned_files: ["fastcore.log"],
                            query: {
                              minutes: 60,
                              levels: ["ERROR"],
                              keyword: "2027-01-01",
                              correlation_id: "",
                            },
                            entries: [
                              {
                                timestamp: "2027-01-01T17:58:00",
                                level: "ERROR",
                                message: "order_id=1234567890 failed",
                              },
                            ],
                          },
                        },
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
    await selectSession("sess-log-card");
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("show-citations", currentMessages()[1]!.id);
    await flushPromises();
    const report = wrapper.findComponent({ name: "FaRuntimeLogReport" });
    expect(report.exists()).toBe(true);
    expect(report.props("results")).toHaveLength(1);
    expect(report.props("results")[0].matched_count).toBe(5);

    // 非超管（logAvailability=hidden）即使误带 logResults 也不渲染日志卡片
    wrapper.unmount();
    sessionStorage.clear();
    api.status.mockResolvedValueOnce({ data: { data: { can_query: false, enabled: false } } });
    api.detail.mockResolvedValueOnce({
      data: {
        success: true,
        data: {
          has_pending_approval: false,
          runs: [
            {
              run_id: "chat-non-admin",
              messages: [
                { role: "user", content: "hi" },
                {
                  role: "assistant",
                  content: "ok",
                  agent_run: {
                    run_id: "run-non-admin",
                    goal: "hi",
                    status: "succeeded",
                    created_at: "2027-01-01T18:00:00+08:00",
                    updated_at: "2027-01-01T18:00:01+08:00",
                    result: "ok",
                    error: null,
                    knowledge_base_ids: [],
                    use_runtime_logs: false,
                    model_calls: 1,
                    tool_calls: 1,
                    last_seq: 2,
                    citations: [],
                    events: [
                      {
                        seq: 2,
                        type: "tool_completed",
                        message: "匹配 1 条",
                        created_at: "2027-01-01T18:00:00+08:00",
                        data: {
                          name: "query_runtime_logs",
                          log_report: {
                            start_time: "",
                            end_time: "",
                            matched_count: 1,
                            returned_count: 1,
                            truncated: false,
                            notice: "",
                          },
                        },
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
    wrapper = mountChat();
    await flushPromises();
    await selectSession("sess-non-admin");
    wrapper
      .getComponent({ name: "FaChatMessages" })
      .vm.$emit("show-citations", currentMessages()[1]!.id);
    await flushPromises();
    expect(wrapper.findComponent({ name: "FaRuntimeLogReport" }).props("results")).toEqual([]);
  });
});
