import { mount, type VueWrapper } from "@vue/test-utils";
import ElementPlus from "element-plus";
import { createI18n } from "vue-i18n";
import { afterEach, describe, expect, it, vi } from "vitest";
import FaAgentApprovalCard from "./FaAgentApprovalCard.vue";
import FaAgentToolCard from "./FaAgentToolCard.vue";
import FaChatInput from "./FaChatInput.vue";
import FaMessageItem from "./FaMessageItem.vue";
import {
  applyAgentSseEvent,
  hasMessagePendingApproval,
  hydrateMessageFromAgentRun,
} from "./chatAgentState";
import type { AgentApprovalCard, AgentToolCard } from "./diagnosticAgentTimeline";
import type { ChatMessage } from "../types";

vi.mock("@stores", () => ({ useUserStoreHook: () => ({ basicInfo: { name: "测试用户" } }) }));

const wrappers: VueWrapper[] = [];
afterEach(() => {
  wrappers.splice(0).forEach((wrapper) => wrapper.unmount());
});

const plugins = [ElementPlus, createI18n({ legacy: false, locale: "zh", messages: { zh: {} } })];

describe("FaAgentToolCard", () => {
  it("toggles details and emits selected citation from tool evidence", async () => {
    const card: AgentToolCard = {
      kind: "tool",
      key: "tool-1",
      name: "query_runtime_logs",
      started: {
        seq: 1,
        type: "tool_started",
        message: "正在查询运行日志",
        data: { name: "query_runtime_logs", call_id: "c1", attempt: 1, arguments: { minutes: 30 } },
        created_at: "2026-12-25T10:00:00+08:00",
      },
      completed: {
        seq: 2,
        type: "tool_completed",
        message: "匹配 2 条日志",
        data: {
          name: "query_runtime_logs",
          call_id: "c1",
          attempt: 1,
          returned_count: 2,
          citations: [{ id: "1", title: "fastcore.log", snippet: "ERROR upstream timeout" }],
        },
        created_at: "2026-12-25T10:00:02+08:00",
      },
    };
    const wrapper = mount(FaAgentToolCard, {
      props: { card, runId: "run-1" },
      global: { plugins },
    });
    wrappers.push(wrapper);

    expect(wrapper.text()).toContain("运行日志");
    expect(wrapper.text()).toContain("已完成");
    expect(wrapper.text()).toContain("返回 2 条证据");
    expect(wrapper.find(".agent-tool-body").exists()).toBe(false);

    await wrapper.get("button.agent-tool-toggle").trigger("click");
    expect(wrapper.find(".agent-tool-body").exists()).toBe(true);
    expect(wrapper.text()).toContain('"minutes": 30');
    expect(wrapper.text()).toContain("匹配 2 条日志");

    await wrapper.get("button.fa-citation-item__title").trigger("click");
    expect(wrapper.emitted("select-citation")?.[0]?.[0]).toMatchObject({
      id: "1",
      title: "fastcore.log",
    });
  });
});

describe("FaAgentApprovalCard", () => {
  const pendingCard: AgentApprovalCard = {
    kind: "approval",
    key: "approval-3",
    approvalId: "ap-1",
    tool: "demo_category_create",
    status: "pending",
    preview: {
      title: "创建分类",
      summary: "将新建分类「办公用品」",
      changes: [{ field: "name", before: "空", after: "办公用品" }],
      affected_ids: [101],
      side_effects: ["新增 1 条分类记录"],
    },
  };

  it("renders preview diff and emits approve/reject decisions", async () => {
    const wrapper = mount(FaAgentApprovalCard, {
      props: { card: pendingCard, runStatus: "awaiting_approval" },
      global: { plugins },
    });
    wrappers.push(wrapper);

    expect(wrapper.text()).toContain("写操作：创建分类");
    expect(wrapper.text()).toContain("办公用品");
    expect(wrapper.text()).toContain("101");
    expect(wrapper.text()).toContain("新增 1 条分类记录");

    const buttons = wrapper.findAll(".approval-actions button");
    expect(buttons).toHaveLength(2);
    await buttons[0]!.trigger("click");
    await buttons[1]!.trigger("click");
    expect(wrapper.emitted("decide")).toEqual([["approve"], ["reject"]]);
  });

  it("locks only approve on 4xx conflict while keeping reject enabled", () => {
    const wrapper = mount(FaAgentApprovalCard, {
      props: {
        card: pendingCard,
        runStatus: "awaiting_approval",
        approvalError: "数据在审批期间已变化",
        approvalConflict: true,
      },
      global: { plugins },
    });
    wrappers.push(wrapper);

    expect(wrapper.get('[role="alert"]').text()).toContain("数据在审批期间已变化");
    const buttons = wrapper.findAll(".approval-actions button");
    expect(buttons[0]!.attributes("disabled")).toBeDefined();
    expect(buttons[1]!.attributes("disabled")).toBeUndefined();
  });
});

describe("chatAgentState SSE reducer and hydration", () => {
  it("merges SSE events, resets chunks on new model_call, and resolves approvals", () => {
    const message: ChatMessage = {
      id: "m-1",
      type: "assistant",
      content: "",
      timestamp: 1,
      loading: true,
    };
    applyAgentSseEvent(message, { type: "agent_run", agent_run_id: "r-1", status: "running" });
    applyAgentSseEvent(message, { type: "chunk", content: "先查日志。", model_call: 1 });
    applyAgentSseEvent(message, {
      type: "analysis",
      seq: 1,
      data: { model_call: 1, text: "先查日志。", complete: true },
      created_at: "2026-12-25T10:00:00+08:00",
    });
    applyAgentSseEvent(message, {
      type: "tool_started",
      seq: 2,
      message: "正在查询运行日志",
      data: { name: "query_runtime_logs", call_id: "c1", attempt: 1, arguments: { minutes: 15 } },
      created_at: "2026-12-25T10:00:01+08:00",
    });
    applyAgentSseEvent(message, {
      type: "tool_completed",
      seq: 3,
      message: "匹配 1 条",
      data: { name: "query_runtime_logs", call_id: "c1", attempt: 1, returned_count: 1 },
      created_at: "2026-12-25T10:00:02+08:00",
    });
    applyAgentSseEvent(message, {
      type: "approval_required",
      seq: 4,
      message: "需要批准创建分类",
      data: {
        approval_id: "ap-9",
        tool: "demo_category_create",
        preview: { title: "创建分类", summary: "新建分类" },
      },
      created_at: "2026-12-25T10:00:03+08:00",
    });

    expect(message.toolCards).toHaveLength(1);
    expect(message.approvals).toHaveLength(1);
    expect(hasMessagePendingApproval(message)).toBe(true);

    applyAgentSseEvent(message, {
      type: "approval_resolved",
      seq: 5,
      event_type: "approval_executed",
      status: "executed",
      data: { approval_id: "ap-9", status: "executed" },
      created_at: "2026-12-25T10:00:05+08:00",
    });
    applyAgentSseEvent(message, { type: "chunk", content: "已完成分类创建。", model_call: 2 });
    applyAgentSseEvent(message, {
      type: "done",
      status: "succeeded",
      result: "已完成分类创建。",
      last_seq: 6,
    });

    // 第 2 轮模型输出不与第 1 轮工具前说明拼接
    expect(message.content).toBe("已完成分类创建。");
    expect(message.approvals?.[0]?.status).toBe("executed");
    expect(hasMessagePendingApproval(message)).toBe(false);
  });

  it("strips content, citations and cards when hydrated agent_run is access_denied", () => {
    const message: ChatMessage = {
      id: "m-log",
      type: "assistant",
      content: "旧内容",
      citations: [{ id: "1", title: "old" }],
      timestamp: 1,
    };
    hydrateMessageFromAgentRun(message, {
      run_id: "r-denied",
      goal: "查日志",
      status: "succeeded",
      created_at: "2026-12-25T10:00:00+08:00",
      updated_at: "2026-12-25T10:00:01+08:00",
      result: null,
      error: null,
      knowledge_base_ids: [],
      use_runtime_logs: true,
      model_calls: 1,
      tool_calls: 1,
      last_seq: 3,
      citations: [],
      events: [],
      access_denied: true,
      access_denied_reason: "仅超级管理员可查看含运行日志的诊断记录",
    });
    expect(message.agentAccessDenied).toBe(true);
    expect(message.content).toBe("");
    expect(message.citations).toEqual([]);
    expect(message.toolCards).toEqual([]);
  });
});

describe("FaMessageItem and FaChatInput inline agent UX", () => {
  it("hides redundant analysis card on simple Q&A and displays access-denied notice cleanly", () => {
    const simple = mount(FaMessageItem, {
      props: {
        message: {
          id: "simple-1",
          type: "assistant",
          content: "你好！",
          timestamp: 1,
          analysisCards: [
            { kind: "analysis", key: "a-1", modelCall: 1, text: "你好！", state: "complete" },
          ],
        },
      },
      global: { plugins, stubs: { FaMarkdownRenderer: true, FaAnswerFeedback: true } },
    });
    wrappers.push(simple);
    expect(simple.find(".agent-inline-stack").exists()).toBe(false);

    const denied = mount(FaMessageItem, {
      props: {
        message: {
          id: "denied-1",
          type: "assistant",
          content: "",
          timestamp: 1,
          agentRunId: "r-1",
          agentAccessDenied: true,
          agentAccessDeniedReason: "仅超级管理员可查看含运行日志的诊断记录",
        },
      },
      global: { plugins, stubs: { FaMarkdownRenderer: true, FaAnswerFeedback: true } },
    });
    wrappers.push(denied);
    expect(denied.get(".agent-access-note").text()).toContain(
      "仅超级管理员可查看含运行日志的诊断记录"
    );
  });

  it("blocks FaChatInput with a clear banner when pending approval exists", async () => {
    const wrapper = mount(FaChatInput, {
      props: {
        blockedReason: "当前会话存在待处理的写操作审批，请先在上方批准或拒绝后再继续提问。",
      },
      global: { plugins, stubs: { FaSvgIcon: true } },
    });
    wrappers.push(wrapper);

    expect(wrapper.get(".input-blocked-banner").text()).toContain("待处理的写操作审批");
    expect(wrapper.get("textarea").attributes("disabled")).toBeDefined();
    expect(wrapper.get('[aria-label="发送消息"]').attributes("disabled")).toBeDefined();
    await wrapper.get("textarea").trigger("keydown", { key: "Enter" });
    expect(wrapper.emitted("send")).toBeUndefined();
  });

  it("does not advance agentLastSeq for events without server seq and ignores transient errors", () => {
    const message: ChatMessage = {
      id: "m-seq",
      type: "assistant",
      content: "",
      timestamp: 1,
      agentRunId: "run-seq",
      agentStatus: "running",
      agentLastSeq: 2,
    };

    applyAgentSseEvent(message, {
      type: "analysis",
      agent_run_id: "run-seq",
      data: { model_call: 1, text: "临时分析", complete: false },
    });
    expect(message.agentLastSeq).toBe(2);

    applyAgentSseEvent(message, {
      type: "error",
      agent_run_id: "run-seq",
      message: "任务流中断，请刷新重试",
    });
    expect(message.agentStatus).toBe("running");

    applyAgentSseEvent(message, {
      type: "error",
      agent_run_id: "run-seq",
      status: "failed",
      message: "执行失败",
    });
    expect(message.agentStatus).toBe("failed");
  });

  it("derives structured logResults strictly from tool_completed events and strips on access_denied", () => {
    const message: ChatMessage = {
      id: "m-log",
      type: "assistant",
      content: "",
      timestamp: 1,
      agentRunId: "run-log",
      agentStatus: "running",
      agentLastSeq: 0,
    };

    // 已废弃的 log_result 事件不会产生 logResults
    applyAgentSseEvent(message, {
      type: "log_result",
      query_index: 1,
      matched_count: 99,
      returned_count: 1,
    });
    expect(message.logResults).toBeUndefined();

    // 现役 tool_completed(name=query_runtime_logs) 正确投影 log_report
    applyAgentSseEvent(message, {
      type: "tool_completed",
      agent_run_id: "run-log",
      seq: 2,
      created_at: "2027-01-01T18:00:00+08:00",
      message: "匹配 3 条",
      data: {
        name: "query_runtime_logs",
        call_id: "c1",
        attempt: 1,
        returned_count: 2,
        citations: [],
        log_report: {
          start_time: "2027-01-01T17:00:00",
          end_time: "2027-01-01T18:00:00",
          matched_count: 3,
          returned_count: 2,
          truncated: false,
          notice: "仅本实例",
          scanned_files: ["fastcore.log"],
          query: { minutes: 60, levels: ["ERROR"], keyword: "2027-01-01", correlation_id: "" },
          entries: [{ timestamp: "2027-01-01T17:59:00", level: "ERROR", message: "boom" }],
        },
      },
    });
    expect(message.logResults).toHaveLength(1);
    expect(message.logResults![0]!.matched_count).toBe(3);
    expect(message.logResults![0]!.query?.keyword).toBe("2027-01-01");
    expect(message.logResults![0]!.entries![0]!.message).toBe("boom");

    // 历史水合时若 access_denied=true，logResults 必须被彻底清空
    hydrateMessageFromAgentRun(message, {
      run_id: "run-log",
      goal: "",
      status: "succeeded",
      created_at: "2027-01-01T18:00:00+08:00",
      updated_at: "2027-01-01T18:00:01+08:00",
      result: null,
      error: null,
      knowledge_base_ids: [],
      use_runtime_logs: true,
      model_calls: 1,
      tool_calls: 1,
      last_seq: 2,
      citations: [],
      events: [],
      access_denied: true,
      access_denied_reason: "仅超级管理员可查看",
    });
    expect(message.logResults).toEqual([]);
  });
});
