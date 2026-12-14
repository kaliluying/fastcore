"""下载 ip2region IPv4 离线库到 ``settings.IP2REGION_DB_PATH``。"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen

# 遵循 backend 约定：导入配置前确保设置 ENVIRONMENT
os.environ.setdefault("ENVIRONMENT", "dev")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config.setting import settings

DEFAULT_URL = "https://github.com/lionsoul2014/ip2region/raw/master/data/ip2region_v4.xdb"


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", default=DEFAULT_URL, help="下载地址")
    parser.add_argument(
        "--sha256",
        default=os.getenv("IP2REGION_SHA256", ""),
        help="期望的 SHA-256 摘要（也可用 IP2REGION_SHA256 环境变量指定）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    target = Path(settings.IP2REGION_DB_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    expected_sha256 = args.sha256.strip().lower()

    print(f"Downloading {args.url} -> {target}")
    digest = hashlib.sha256()
    size = 0
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".ip2region-", suffix=".tmp", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            with urlopen(args.url, timeout=60) as resp:
                while chunk := resp.read(65536):
                    tmp.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
        if size == 0:
            print("Error: downloaded file is empty", file=sys.stderr)
            return 1
        actual_sha256 = digest.hexdigest()
        if expected_sha256 and actual_sha256 != expected_sha256:
            print(
                f"Error: SHA-256 mismatch (expected {expected_sha256}, got {actual_sha256})",
                file=sys.stderr,
            )
            return 1
        os.replace(tmp_path, target)
        tmp_path = None
        print(f"Done ({size} bytes, sha256={actual_sha256})")
        return 0
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
