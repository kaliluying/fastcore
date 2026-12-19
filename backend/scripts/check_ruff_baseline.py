"""Ruff G004 baseline: allow existing Loguru f-strings and reject new ones."""

import collections
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASELINE = pathlib.Path(__file__).with_name("ruff-baseline.json")


def current_errors() -> collections.Counter[str]:
    proc = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "app", "tests", "--output-format", "json", "--no-fix"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if proc.returncode not in (0, 1):
        sys.exit(f"ruff 执行失败（exit={proc.returncode}）：{proc.stderr[-2000:]}")
    diagnostics = json.loads(proc.stdout)
    errors: collections.Counter[str] = collections.Counter()
    for diagnostic in diagnostics:
        path = pathlib.Path(diagnostic["filename"]).resolve().relative_to(ROOT).as_posix()
        row = diagnostic["location"]["row"]
        source = pathlib.Path(diagnostic["filename"]).read_text().splitlines()[row - 1].strip()
        key = "|".join((path, diagnostic["code"], source))
        errors[key] += 1
    return errors


def new_errors(current: collections.Counter[str], baseline: collections.Counter[str]) -> collections.Counter[str]:
    return current - baseline


def main() -> int:
    errors = current_errors()
    if "--update" in sys.argv:
        BASELINE.write_text(json.dumps(dict(sorted(errors.items())), ensure_ascii=False, indent=2) + "\n")
        print(f"Ruff 基线已写入：{sum(errors.values())} 个存量错误")
        return 0

    baseline = collections.Counter(json.loads(BASELINE.read_text()) if BASELINE.exists() else {})
    if additions := new_errors(errors, baseline):
        for key, count in sorted(additions.items()):
            message = "：改用 Loguru 参数化格式，例如 logger.info(\"text {}\", value)" if "|G004|" in key else ""
            print(f"+{count} {key}{message}")
        print(f"新增 {sum(additions.values())} 个 Ruff 错误；基线为 {sum(baseline.values())}")
        return 1
    print(f"无新增 Ruff 错误（基线 {sum(baseline.values())} 个）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
