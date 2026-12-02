import ipaddress
from pathlib import Path
from typing import Any

from app.config.setting import settings
from app.core.logger import logger

try:
    import ip2region.searcher as xdb
    import ip2region.util as xdb_util
except ImportError:  # pragma: no cover - 可选运行时容错
    xdb = None
    xdb_util = None

LOCATION_INTRANET = "内网IP"
LOCATION_DISABLED = "未解析(已关闭归属地查询)"
LOCATION_UNKNOWN = "未知"

_searcher: Any = None
_searcher_init_failed = False


def _resolve_xdb_path() -> Path:
    return Path(settings.IP2REGION_DB_PATH)


def _reset_searcher() -> None:
    """重置离线查询器状态（测试或更新 xdb 文件后使用）。"""
    global _searcher, _searcher_init_failed
    _searcher = None
    _searcher_init_failed = False


def _get_searcher() -> Any:
    """懒加载 ip2region 内存查询器，缺失或损坏时不阻断登录主流程。"""
    global _searcher, _searcher_init_failed
    if _searcher is not None:
        return _searcher
    if _searcher_init_failed:
        return None
    if xdb is None or xdb_util is None:
        _searcher_init_failed = True
        logger.warning("未安装 py-ip2region，IP 归属地将统一降级为「未知」")
        return None

    xdb_path = _resolve_xdb_path()
    if not xdb_path.is_file():
        _searcher_init_failed = True
        logger.warning(f"IP 归属地离线库不存在，归属地将降级为「未知」: {xdb_path}")
        return None

    try:
        buffer = xdb_util.load_content_from_file(str(xdb_path))
        _searcher = xdb.new_with_buffer(xdb_util.IPv4, buffer)
        logger.info(f"IP 归属地离线库加载完成: {xdb_path}")
    except Exception as exc:
        _searcher_init_failed = True
        logger.warning(f"IP 归属地离线库加载失败，归属地将降级为「未知」: {xdb_path} ({exc})")
    return _searcher


def _format_region(raw: str) -> str:
    """格式化 ip2region 五段文本 ``国家|省|城市|运营商|ISO码``。"""
    parts = [part.strip() for part in raw.split("|")[:4] if part.strip() and part.strip() != "0"]
    if not parts:
        return ""
    if parts[0] == "中国" and len(parts) > 1:
        parts = parts[1:]
    return " ".join(parts)


class IpLocalUtil:
    """获取 IP 归属地工具类（ip2region 离线库，无外网请求）。"""

    @classmethod
    def is_valid_ip(cls, ip: str | None) -> bool:
        """校验 IPv4/IPv6 格式是否合法。"""
        if not ip:
            return False
        try:
            ipaddress.ip_address(ip.strip())
            return True
        except ValueError:
            return False

    @classmethod
    def is_private_ip(cls, ip: str | None) -> bool:
        """判断是否为内网、回环或链路本地地址。"""
        if not ip:
            return False
        try:
            addr = ipaddress.ip_address(ip.strip())
        except ValueError:
            return False
        return addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved

    @classmethod
    async def resolve_location_for_log(cls, ip: str | None) -> str | None:
        """登录与操作日志写入 ``login_location`` 时的统一离线解析入口。"""
        if not ip:
            return None
        if not settings.IP_LOCATION_ENABLE:
            return LOCATION_INTRANET if cls.is_private_ip(ip) else LOCATION_DISABLED
        return await cls.get_ip_location(ip)

    @classmethod
    async def get_ip_location(cls, ip: str) -> str:
        """使用 ip2region 离线查询 IP 归属地，不发起任何外网请求。"""
        candidate = (ip or "").strip()
        if not cls.is_valid_ip(candidate):
            logger.debug(f"跳过非标准 IP 归属地解析: {ip}")
            return LOCATION_UNKNOWN

        if cls.is_private_ip(candidate):
            return LOCATION_INTRANET

        addr = ipaddress.ip_address(candidate)
        if addr.version != 4:
            return LOCATION_UNKNOWN

        searcher = _get_searcher()
        if searcher is None:
            return LOCATION_UNKNOWN

        try:
            region = searcher.search(candidate)
            formatted = _format_region(str(region or ""))
            return formatted or LOCATION_UNKNOWN
        except Exception as exc:
            logger.warning(f"IP 归属地离线查询失败: {candidate} ({exc})")
            return LOCATION_UNKNOWN
