"""经真实 Magpie 供应商验证应用模型链路：配置保存、能力检查、真实对话、用量落库。

与 agent_acceptance 的隔离环境一致：临时 MySQL/Redis + 生产启动路径，唯一区别是模型端点
指向本机 Magpie（http://127.0.0.1:3425/v1），不再使用脚本化替身。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_acceptance import PASSWORD, SCRIPT, Processes, provision, wait_until

MAGPIE_URL = os.environ.get("MAGPIE_URL", "http://127.0.0.1:3425/v1")
MAGPIE_KEY = os.environ.get("MAGPIE_KEY", "magpie")
MAGPIE_MODEL = os.environ.get("MAGPIE_MODEL", "auto/gpt-6-luna")


def run(database_type: str = "mysql") -> None:
    import httpx
    from sqlalchemy import URL, create_engine, text

    root = Path(tempfile.mkdtemp(prefix=f"fastcore-integration-magpie-{database_type}-"))
    processes = Processes(root)
    checks: list[dict] = []
    print(f"Magpie acceptance artifacts: {root}", flush=True)
    try:
        environment, api_port, _, _ = provision(root, database_type, processes)
        environment.update({
            "ENVIRONMENT": "dev",
            "OPENAI_API_KEY": MAGPIE_KEY,
            "OPENAI_MODEL": MAGPIE_MODEL,
            "OPENAI_BASE_URL": MAGPIE_URL,
            "MODEL_ALLOWED_HOSTS": '["127.0.0.1"]',
        })
        child = processes.start(
            "backend", [sys.executable, str(SCRIPT), "--serve", str(api_port), "--mode", "normal"], environment)

        def passed(name: str, evidence: object) -> None:
            checks.append({"name": name, "status": "PASS", "evidence": evidence})
            print(f"  PASS {name}: {evidence}", flush=True)

        with httpx.Client(base_url=f"http://127.0.0.1:{api_port}", timeout=90, trust_env=False) as client:
            def data(response):
                assert response.status_code == 200, (
                    f"{response.request.method} {response.request.url.path}: {response.status_code}: {response.text[:400]}")
                payload = response.json()
                assert payload["success"] is True, payload.get("msg")
                return payload["data"]

            def ready():
                try:
                    return client.get("/common/health/ready").status_code == 200
                except httpx.TransportError:
                    return False

            wait_until(ready, timeout=180, description="dev lifespan and migration")
            token = data(client.post("/system/auth/login", data={"username": "admin", "password": PASSWORD}))["access_token"]
            headers = {"Authorization": "Bearer " + token}

            started = time.monotonic()
            saved = data(client.put("/ai/chat/model-config", headers=headers, json={
                "chat_protocol": "openai", "openai_base_url": MAGPIE_URL,
                "openai_model": MAGPIE_MODEL, "openai_api_key": MAGPIE_KEY,
            }))
            assert saved["openai_base_url"] == MAGPIE_URL and saved["openai_model"] == MAGPIE_MODEL, saved
            # 明文 key 不得回显；临时目录名里含 "magpie"，比较时排除路径字段。
            visible = {key: value for key, value in saved.items() if key != "chroma_persist_dir"}
            assert saved["openai_api_key_configured"] is True, saved
            assert "openai_api_key" not in saved and MAGPIE_KEY not in json.dumps(visible), saved
            passed("model config saved with encrypted key and SSRF allowlist", {
                "base_url": saved["openai_base_url"], "model": saved["openai_model"],
                "api_key_configured": saved["openai_api_key_configured"],
                "elapsed_ms": round((time.monotonic() - started) * 1000),
            })

            started = time.monotonic()
            capabilities = data(client.post("/ai/chat/model-config/check", headers=headers, json={
                "chat_protocol": "openai", "openai_base_url": MAGPIE_URL,
                "openai_model": MAGPIE_MODEL, "openai_api_key": MAGPIE_KEY,
            }))
            results = {item["capability"]: item for item in capabilities["results"]}
            assert set(results) == {"complete", "stream", "tools"}, results
            assert all(item["status"] == "passed" for item in results.values()), results
            passed("real Magpie complete/stream/tool-calling through LangChainChatModel", {
                "protocol": capabilities["protocol"], "model": capabilities["model"],
                "results": {name: {"status": item["status"], "latency_ms": item["latency_ms"]}
                            for name, item in results.items()},
                "elapsed_ms": round((time.monotonic() - started) * 1000),
            })

            started = time.monotonic()
            answer = data(client.post("/ai/chat/ai-chat", headers=headers, json={
                "message": "这是普通知识问答，与系统日志无关。只回复四个字：春华秋实", "knowledge_base_ids": [],
            }))
            assert answer["response"].strip(), answer
            assert answer["session_id"], answer
            passed("real non-stream chat answered by Magpie", {
                "session_id": answer["session_id"], "response": answer["response"][:200],
                "elapsed_ms": round((time.monotonic() - started) * 1000),
            })

            url = URL.create("mysql+pymysql" if database_type == "mysql" else "postgresql+psycopg",
                             username=environment["DATABASE_USER"], host="127.0.0.1",
                             port=int(environment["DATABASE_PORT"]), database=environment["DATABASE_NAME"])
            engine = create_engine(url)
            try:
                with engine.connect() as connection:
                    sessions = [dict(row._mapping) for row in connection.execute(text(
                        "SELECT session_id, session_data, runs FROM ai_chat_session"))]
                    usage = [dict(row._mapping) for row in connection.execute(text(
                        "SELECT purpose, model, status, input_tokens, output_tokens FROM ai_usage_record ORDER BY id"))]
                assert any(answer["session_id"] == row["session_id"] for row in sessions), sessions

                def stored_contents(row: dict) -> list[str]:
                    runs = row["runs"]
                    if isinstance(runs, str):
                        runs = json.loads(runs)
                    return [
                        message.get("content", "")
                        for run in runs or []
                        for message in run.get("messages", [])
                        if isinstance(message, dict)
                    ]

                assert any(
                    answer["response"][:12] in content
                    for row in sessions
                    for content in stored_contents(row)
                ), "assistant reply was not persisted"
                assert {row["purpose"] for row in usage} >= {"capability_check", "agent"}, usage
                # 记忆工作流是异步队列，落库时可能仍为 pending；这里只要求没有失败记录，
                # 且真实对话本身已经成功计费。
                assert all(row["status"] in {"succeeded", "pending"} for row in usage), usage
                assert any(row["purpose"] == "agent" and row["status"] == "succeeded" for row in usage), usage
                passed("real database persisted chat session and model usage", {
                    "sessions": len(sessions), "usage": usage,
                })
            finally:
                engine.dispose()
        assert child.poll() is None
        print(f"{database_type}: PASS ({len(checks)} checks)", flush=True)
    finally:
        processes.close()
        (root / "magpie-results.json").write_text(json.dumps({"checks": checks}, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", nargs="?", default="mysql", choices=("mysql", "postgresql", "both"))
    arguments = parser.parse_args()
    database_types = ["mysql", "postgresql"] if arguments.database == "both" else [arguments.database]
    failed = False
    for database_type in database_types:
        try:
            run(database_type)
        except Exception as error:
            failed = True
            print(f"{database_type}: FAIL: {error}", flush=True)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
