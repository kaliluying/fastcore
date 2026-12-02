"""下载 ip2region IPv4 离线库到 ``settings.IP2REGION_DB_PATH``。"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.request import urlopen

# 遵循 backend 约定：导入配置前确保设置 ENVIRONMENT
os.environ.setdefault("ENVIRONMENT", "dev")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config.setting import settings  # noqa: E402

DEFAULT_URL = "https://github.com/lionsoul2014/ip2region/raw/master/data/ip2region_v4.xdb"


def main() -> int:
    target = Path(settings.IP2REGION_DB_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    url = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL
    print(f"Downloading {url} -> {target}")
    with urlopen(url, timeout=60) as resp:  # noqa: S310 - 显式管理员命令行工具
        target.write_bytes(resp.read())
    print(f"Done ({target.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
