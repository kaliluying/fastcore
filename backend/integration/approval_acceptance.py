"""真实数据库上的写操作审批验收：dev 环境 + 脚本化模型 + 真实 HTTP。

复用 agent_acceptance 的隔离数据库/Redis/启动脚本，验证 demo 分类写工具的完整链路：
提交 → 等待批准 → 批准后执行一次 → 拒绝不执行 → 软删除。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_acceptance import PASSWORD, SCRIPT, Processes, provision, wait_until

NAME = "AI 审批验收分类"
STATE: dict[str, int] = {}


def model_message(payload: dict) -> dict:
    messages = payload["messages"]
    goal = next(item["content"] for item in messages if item["role"] == "user")
    decided = any(item.get("tool_calls") for item in messages if item["role"] == "assistant")
    if decided:
        return {"role": "assistant", "content": (
            "## 问题摘要\n已按批准结果处理分类。\n## 已证实事实\n写操作只在批准后执行一次。"
            "\n## 可能原因及不确定性\n无。\n## 建议排查步骤\n无。"
        )}
    if "删除" in goal:
        arguments = {"ids": [STATE["id"]]}
        name = "demo_category_delete"
    else:
        arguments = {"name": NAME, "order": 1, "status": 0, "description": "AI 审批验收"}
        name = "demo_category_create"
    return {"role": "assistant", "content": "准备提交写操作预览。", "tool_calls": [
        {"id": f"call-{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]}


@contextmanager
def model_server(port: int):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                message = model_message(payload)
                if not payload.get("stream"):
                    body = json.dumps({"id": "chatcmpl-approval", "object": "chat.completion", "created": int(time.time()),
                                       "model": "isolated-agent", "choices": [{"index": 0, "message": message,
                                       "finish_reason": "tool_calls" if message.get("tool_calls") else "stop"}],
                                       "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()

                def send(delta, *, finish=None, usage=False):
                    chunk = {"id": "chatcmpl-approval", "object": "chat.completion.chunk", "created": int(time.time()),
                             "model": "isolated-agent",
                             "choices": [] if usage else [{"index": 0, "delta": delta, "finish_reason": finish}]}
                    if usage:
                        chunk["usage"] = {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}
                    self.wfile.write(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode())
                    self.wfile.flush()

                send({"role": "assistant"})
                send({"content": message["content"]})
                for index, call in enumerate(message.get("tool_calls", [])):
                    send({"tool_calls": [{"index": index, "id": call["id"], "type": "function",
                                          "function": call["function"]}]})
                send({}, finish="tool_calls" if message.get("tool_calls") else "stop")
                send({}, usage=True)
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as error:
                print(f"model server error: {error}", flush=True)
                self.send_error(500)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def verify(root: Path, environment: dict, port: int) -> list[str]:
    import httpx
    from sqlalchemy import URL, create_engine, text

    url = URL.create("mysql+pymysql" if environment["DATABASE_TYPE"] == "mysql" else "postgresql+psycopg",
                     username=environment["DATABASE_USER"], host="127.0.0.1",
                     port=int(environment["DATABASE_PORT"]), database=environment["DATABASE_NAME"])
    engine = create_engine(url)
    checks: list[str] = []

    def rows(sql: str) -> list[dict]:
        with engine.connect() as connection:
            return [dict(row._mapping) for row in connection.execute(text(sql))]

    def passed(name: str, evidence: object) -> None:
        checks.append(name)
        print(f"  PASS {name}: {evidence}", flush=True)

    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30, trust_env=False) as client:
        def data(response):
            assert response.status_code == 200, f"{response.request.method} {response.request.url.path}: {response.status_code}: {response.text[:400]}"
            payload = response.json()
            assert payload["success"] is True, payload.get("msg")
            return payload["data"]

        def ready():
            try:
                return client.get("/common/health/ready").status_code == 200
            except httpx.TransportError:
                return False
        wait_until(ready, timeout=120, description="dev lifespan and migration")
        token = data(client.post("/system/auth/login", data={"username": "admin", "password": PASSWORD}))["access_token"]
        headers = {"Authorization": "Bearer " + token}

        def parse_sse(text: str) -> list[dict]:
            return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]

        def create(goal: str) -> str:
            response = client.post(
                "/ai/chat/stream",
                headers=headers,
                json={
                    "request_id": f"approval-{len(checks)}-{int(time.time() * 1000)}",
                    "message": goal,
                    "knowledge_base_ids": [],
                    "use_runtime_logs": False,
                    "allow_write_tools": True,
                },
            )
            assert response.status_code == 200, f"POST /ai/chat/stream: {response.status_code}: {response.text[:400]}"
            events = parse_sse(response.text)
            run_event = next((item for item in events if item.get("type") == "agent_run"), None)
            assert run_event and run_event.get("agent_run_id"), events
            return str(run_event["agent_run_id"])

        def detail(run_id: str) -> dict:
            return data(client.get(f"/ai/chat/agent-runs/{run_id}", headers=headers))

        def waiting(run_id: str) -> dict:
            def reached():
                current = detail(run_id)
                if current["status"] in {"failed", "cancelled"}:
                    raise AssertionError(current)
                return current if current["status"] == "awaiting_approval" else None
            return wait_until(reached, timeout=60, description="approval preview")

        def finished(run_id: str) -> dict:
            def reached():
                current = detail(run_id)
                if current["status"] in {"failed", "cancelled", "awaiting_approval"}:
                    raise AssertionError(current)
                return current if current["status"] == "succeeded" else None
            return wait_until(reached, timeout=60, description="run resumed and succeeded")

        def approval(run: dict) -> dict:
            event = next(item for item in run["events"] if item["type"] == "approval_required")
            return event["data"]

        # 1. 新建：预览不落库，批准后只执行一次
        run_id = create(f"新建一个名为 {NAME} 的分类")
        run = waiting(run_id)
        pending = approval(run)
        assert pending["tool"] == "demo_category_create", pending
        assert pending["preview"]["changes"][0]["after"] == NAME, pending
        assert rows(f"SELECT id FROM demo_category WHERE name = '{NAME}'") == []
        passed("write tool paused before touching the database", pending["preview"]["summary"])

        approved = data(client.post(f"/ai/chat/agent-runs/{run_id}/approvals/{pending['approval_id']}",
                                    headers=headers, json={"decision": "approve"}))
        assert approved["status"] == "executed" and approved["run_status"] in {"pending", "running"}, approved
        finished(run_id)
        created = rows(f"SELECT id, is_deleted FROM demo_category WHERE name = '{NAME}'")
        assert len(created) == 1, created
        STATE["id"] = created[0]["id"]
        passed("approval executed the create exactly once", created)

        again = data(client.post(f"/ai/chat/agent-runs/{run_id}/approvals/{pending['approval_id']}",
                                 headers=headers, json={"decision": "approve"}))
        assert again["status"] == "executed" and again["run_status"] == "succeeded", again
        assert len(rows(f"SELECT id FROM demo_category WHERE name = '{NAME}'")) == 1
        recorded = rows(f"SELECT status, decided_id FROM ai_agent_approval WHERE approval_id = '{pending['approval_id']}'")
        assert recorded and recorded[0]["status"] == "executed" and recorded[0]["decided_id"], recorded
        passed("repeated approval stayed idempotent", recorded)

        # 2. 删除：拒绝后数据仍在
        run_id = create(f"删除分类 {NAME}")
        run = waiting(run_id)
        rejected = approval(run)
        assert rejected["tool"] == "demo_category_delete", rejected
        assert rejected["preview"]["affected_ids"] == [STATE["id"]], rejected["preview"]
        data(client.post(f"/ai/chat/agent-runs/{run_id}/approvals/{rejected['approval_id']}",
                         headers=headers, json={"decision": "reject"}))
        finished(run_id)
        assert rows(f"SELECT is_deleted FROM demo_category WHERE id = {STATE['id']}")[0]["is_deleted"] in (0, False)
        passed("rejected delete left the row untouched", rejected["preview"]["summary"])

        # 3. 删除：批准后软删除
        run_id = create(f"删除分类 {NAME}")
        run = waiting(run_id)
        confirmed = approval(run)
        data(client.post(f"/ai/chat/agent-runs/{run_id}/approvals/{confirmed['approval_id']}",
                         headers=headers, json={"decision": "approve"}))
        finished(run_id)
        assert rows(f"SELECT is_deleted FROM demo_category WHERE id = {STATE['id']}")[0]["is_deleted"] in (1, True)
        passed("approved delete soft-deleted the row", confirmed["preview"]["summary"])

        statuses = sorted(item["status"] for item in rows("SELECT status FROM ai_agent_approval"))
        assert statuses == ["executed", "executed", "rejected"], statuses
        passed("approval ledger recorded every decision", statuses)

        # 4. 浏览器：真实 Chrome 里预览卡片 → 点击批准 → 数据库落库
        browser_name = f"{NAME} 浏览器"
        created = data(client.post("/demo/category/create", headers=headers, json={
            "name": browser_name, "order": 2, "status": 0, "description": "浏览器审批验收"}))
        STATE["id"] = created["id"]
        node = shutil.which("node")
        assert node, "node is required for the browser approval check"
        environment_variables = dict(os.environ, FASTCORE_INTEGRATION_ROOT=str(root),
                                     FASTCORE_APPROVAL_NAME=browser_name)
        result = subprocess.run(
            [node, str(Path(__file__).with_name("approval_browser_checks.cjs")), str(port)],
            cwd=Path(__file__).resolve().parent, env=environment_variables,
            capture_output=True, text=True, timeout=900,
        )
        assert result.returncode == 0, result.stderr[-2000:]
        assert rows(f"SELECT is_deleted FROM demo_category WHERE id = {STATE['id']}")[0]["is_deleted"] in (1, True)
        browser_ledger = rows("SELECT status FROM ai_agent_approval WHERE tool_name = 'demo_category_delete'")
        assert sorted(item["status"] for item in browser_ledger) == ["executed", "executed", "rejected"], browser_ledger
        passed("browser approval executed the delete through real UI clicks",
               json.loads((root / "approval-browser-results.json").read_text())["afterApproval"])
    return checks


def run(database_types: list[str]) -> None:
    suite = Path(tempfile.mkdtemp(prefix="fastcore-integration-approval-suite-"))
    print(f"Approval acceptance artifacts: {suite}", flush=True)
    failed = False
    for database_type in database_types:
        root = Path(tempfile.mkdtemp(prefix=f"fastcore-integration-approval-{database_type}-", dir=suite))
        processes = Processes(root)
        try:
            environment, api_port, model_port, _ = provision(root, database_type, processes)
            environment["ENVIRONMENT"] = "dev"
            child = processes.start("backend", [sys.executable, str(SCRIPT), "--serve", str(api_port), "--mode", "normal"],
                                    environment)
            with model_server(model_port):
                checks = verify(root, environment, api_port)
            assert child.poll() is None
            print(f"{database_type}: PASS ({len(checks)} checks)", flush=True)
        except Exception as error:
            failed = True
            print(f"{database_type}: FAIL: {error}", flush=True)
        finally:
            processes.close()
    if failed:
        raise RuntimeError(f"Approval acceptance incomplete; see {suite}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", nargs="?", default="both", choices=("mysql", "postgresql", "both"))
    arguments = parser.parse_args()
    run(["mysql", "postgresql"] if arguments.database == "both" else [arguments.database])
    os._exit(0)
