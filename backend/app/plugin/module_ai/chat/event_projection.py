"""Agent 任务事件的共享 SSE 投影：首流与续流在同一处维护字段、顺序与引用累积。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

APPROVAL_EVENT_STATUS: dict[str, str] = {
    "approval_approved": "approved",
    "approval_rejected": "rejected",
    "approval_executed": "executed",
}


def merge_citations(
    existing: list[dict[str, Any]], incoming: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {
        str(item["id"]): item for item in existing if isinstance(item, dict) and "id" in item
    }
    order = [str(item["id"]) for item in existing if isinstance(item, dict) and "id" in item]
    for item in incoming:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or (len(order) + 1))
        if cid not in by_id:
            order.append(cid)
        by_id[cid] = {**item, "id": cid}
    return [by_id[cid] for cid in order]


@dataclass
class AgentEventProjection:
    """把原始 Agent 事件投影为 SSE 载荷，并维护 seq、工具计数与引用累积。"""

    agent_run_id: str | None
    structured: bool
    started_stage: str = "analyzing"
    last_seq: int = 0
    used_tool_count: int = 0
    cumulative_citations: list[dict[str, Any]] = field(default_factory=list)
    last_emitted_citations: list[dict[str, Any]] = field(default_factory=list)
    response_chunks: list[str] = field(default_factory=list)
    current_chunk_model_call: int | None = None
    streamed_final_chunks: bool = False

    def observe(self, raw_event: dict[str, Any]) -> str:
        seq = raw_event.get("seq")
        if isinstance(seq, int):
            self.last_seq = max(self.last_seq, seq)
        return str(raw_event.get("type") or "")

    def stage_events(self, raw_event: dict[str, Any], event_type: str) -> list[dict[str, Any]]:
        if not self.structured:
            return []
        if event_type in {"started", "recovering"}:
            stage = self.started_stage if event_type == "started" else "analyzing"
        else:
            stage = "analyzing" if self.used_tool_count else "generating"
        return [{"type": "stage", "stage": stage}]

    def tool_started(self, raw_event: dict[str, Any]) -> list[dict[str, Any]]:
        self.used_tool_count += 1
        self.streamed_final_chunks = False
        if not self.structured:
            return []
        tool_data = raw_event.get("data") or {}
        tool_name = str(tool_data.get("name") or "")
        return [
            {"type": "stage", "stage": "querying_logs" if tool_name == "query_runtime_logs" else "retrieving"},
            self._tool_event("tool_started", raw_event, tool_data),
        ]

    def tool_completed(self, raw_event: dict[str, Any]) -> list[dict[str, Any]]:
        tool_data = raw_event.get("data") or {}
        tool_citations = tool_data.get("citations") or []
        if isinstance(tool_citations, list) and tool_citations:
            self.cumulative_citations = merge_citations(self.cumulative_citations, tool_citations)
        if not self.structured:
            return []
        events = [self._tool_event("tool_completed", raw_event, tool_data)]
        if self.cumulative_citations:
            self.last_emitted_citations = list(self.cumulative_citations)
            events.append({"type": "citations", "citations": list(self.cumulative_citations)})
        events.append({"type": "stage", "stage": "analyzing"})
        return events

    def _tool_event(
        self, event_type: str, raw_event: dict[str, Any], tool_data: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "type": event_type,
            "agent_run_id": self.agent_run_id,
            "seq": raw_event.get("seq"),
            "created_at": raw_event.get("created_at"),
            "message": raw_event.get("message", ""),
            "data": tool_data,
        }

    def analysis_events(self, raw_event: dict[str, Any]) -> list[dict[str, Any]]:
        if not self.structured:
            return []
        return [
            {
                "type": "analysis",
                "agent_run_id": self.agent_run_id,
                "seq": raw_event.get("seq"),
                "created_at": raw_event.get("created_at"),
                "message": raw_event.get("message", ""),
                "data": raw_event.get("data") or {},
            }
        ]

    def chunk_events(self, raw_event: dict[str, Any]) -> list[Any]:
        content = raw_event.get("content")
        if not isinstance(content, str) or not content:
            return []
        model_call = raw_event.get("model_call")
        if model_call != self.current_chunk_model_call:
            self.response_chunks = []
            self.current_chunk_model_call = model_call
        self.response_chunks.append(content)
        self.streamed_final_chunks = True
        if not self.structured:
            return [content]
        return [
            {
                "type": "chunk",
                "content": content,
                "agent_run_id": self.agent_run_id,
                **({"model_call": model_call} if model_call is not None else {}),
            }
        ]

    def approval_required_event(self, raw_event: dict[str, Any]) -> dict[str, Any] | None:
        if not self.structured:
            return None
        return {
            "type": "approval_required",
            "agent_run_id": self.agent_run_id,
            "seq": raw_event.get("seq"),
            "created_at": raw_event.get("created_at"),
            "message": raw_event.get("message", ""),
            "data": raw_event.get("data") or {},
        }

    def approval_resolved_events(
        self, raw_event: dict[str, Any], event_type: str
    ) -> list[dict[str, Any]]:
        if not self.structured or event_type not in APPROVAL_EVENT_STATUS:
            return []
        return [
            {
                "type": "approval_resolved",
                "agent_run_id": self.agent_run_id,
                "seq": raw_event.get("seq"),
                "created_at": raw_event.get("created_at"),
                "message": raw_event.get("message", ""),
                "event_type": event_type,
                "status": APPROVAL_EVENT_STATUS[event_type],
                "data": raw_event.get("data") or {},
            }
        ]

    def succeeded_result(self, raw_event: dict[str, Any], *, use_streamed_chunks: bool) -> str:
        result = raw_event.get("result")
        if result:
            return str(result)
        return "".join(self.response_chunks) if use_streamed_chunks else ""

    def succeeded_citations(
        self, raw_event: dict[str, Any], fallback: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        raw_citations = raw_event.get("citations")
        if isinstance(raw_citations, list) and raw_citations:
            return raw_citations
        if self.cumulative_citations:
            return list(self.cumulative_citations)
        return list(fallback)

    def empty_result_event(self, message: str) -> dict[str, Any] | str:
        if not self.structured:
            return message
        return {
            "type": "error",
            "message": message,
            "error_code": "model_empty_response",
            "status_code": 502,
        }

    def final_chunk_event(self, content: str) -> dict[str, Any] | str:
        if not self.structured:
            return content
        return {"type": "chunk", "content": content, "agent_run_id": self.agent_run_id}

    def final_citation_events(
        self, final_citations: list[dict[str, Any]], *, dedupe: bool
    ) -> list[dict[str, Any]]:
        if not self.structured or not final_citations:
            return []
        if dedupe and final_citations == self.last_emitted_citations:
            return []
        self.last_emitted_citations = list(final_citations)
        return [{"type": "citations", "citations": list(final_citations)}]

    def done_event(self, status: str, *, session_id: Any, run_id: Any, **extra: Any) -> dict[str, Any]:
        return {
            "type": "done",
            "session_id": session_id,
            "run_id": run_id,
            "agent_run_id": self.agent_run_id,
            "status": status,
            **extra,
            "last_seq": self.last_seq,
        }

    def failed_event(
        self, raw_event: dict[str, Any], *, data_keys: tuple[str, ...], default_message: str
    ) -> dict[str, Any] | str:
        raw_fail_data = raw_event.get("data")
        fail_data: dict[str, Any] = raw_fail_data if isinstance(raw_fail_data, dict) else {}
        err_msg = str(raw_event.get("error") or raw_event.get("message") or default_message)
        if not self.structured:
            return err_msg
        payload: dict[str, Any] = {
            "type": "error",
            "message": err_msg,
            "agent_run_id": self.agent_run_id,
            "status": "failed",
        }
        for key in data_keys:
            if key in fail_data:
                payload[key] = fail_data[key]
        return payload

    def cancelled_events(self, raw_event: dict[str, Any]) -> list[Any]:
        if not self.structured:
            return []
        return [
            {
                "type": "cancelled",
                "agent_run_id": self.agent_run_id,
                "status": "cancelled",
                "message": raw_event.get("message", ""),
            }
        ]
