"""pyright 基线检查：拦截新增类型错误，存量错误按文件与消息计数记账。

重整存量错误后执行 `uv run python scripts/check_types.py --update` 更新基线。
"""

import collections
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASELINE = pathlib.Path(__file__).with_name("pyright-baseline.json")


def current_errors() -> collections.Counter[str]:
    # 显式指定解释器，避免 pyright 未识别 venv 时把第三方导入误报为缺失。
    proc = subprocess.run(
        [sys.executable, "-m", "pyright", "--pythonpath", sys.executable, "--outputjson"],
        cwd=ROOT, capture_output=True, text=True,
    )
    if proc.returncode not in (0, 1):
        sys.exit(f"pyright 执行失败（exit={proc.returncode}）：{proc.stderr[-2000:]}")
    report = json.loads(proc.stdout)
    return collections.Counter(
        "|".join(
            [pathlib.Path(d["file"]).relative_to(ROOT).as_posix(), d.get("rule") or "", " ".join(d["message"].split())]
        )
        for d in report.get("generalDiagnostics", [])
        if d["severity"] == "error"
    )


def main() -> int:
    counts = current_errors()
    if "--update" in sys.argv:
        BASELINE.write_text(json.dumps(dict(sorted(counts.items())), ensure_ascii=False, indent=2) + "\n")
        print(f"基线已写入 {BASELINE.relative_to(ROOT)}：{len(counts)} 类共 {sum(counts.values())} 个错误")
        return 0
    baseline = collections.Counter(json.loads(BASELINE.read_text()) if BASELINE.exists() else {})
    if new := counts - baseline:
        for key, count in sorted(new.items()):
            print(f"+{count} {key}")
        print(f"新增 {sum(new.values())} 个类型错误，基线为 {sum(baseline.values())}")
        return 1
    print(f"无新增类型错误（基线 {sum(baseline.values())} 个）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
