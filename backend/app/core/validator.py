import re
from datetime import date, datetime, time
from typing import Annotated, Any

from pydantic import AfterValidator, PlainSerializer, WithJsonSchema

from app.common.constant import DATE_DISPLAY_FMT, DATETIME_DISPLAY_FMT, TIME_DISPLAY_FMT

# 自定义日期时间字符串类型
DateTimeStr = Annotated[
    datetime,
    AfterValidator(lambda x: datetime_validator(x)),
    PlainSerializer(
        lambda x: x.strftime(DATETIME_DISPLAY_FMT) if isinstance(x, datetime) else str(x),
        return_type=str,
        when_used="json",
    ),
    WithJsonSchema({"type": "string"}, mode="serialization"),
]

# 自定义日期字符串类型
DateStr = Annotated[
    date,
    AfterValidator(lambda x: date_validator(x)),
    PlainSerializer(
        lambda x: x.strftime(DATE_DISPLAY_FMT) if isinstance(x, date) else str(x),
        return_type=str,
        when_used="json",
    ),
    WithJsonSchema({"type": "string"}, mode="serialization"),
]

# 自定义时间字符串类型
TimeStr = Annotated[
    time,
    AfterValidator(lambda x: time_validator(x)),
    PlainSerializer(
        lambda x: x.strftime(TIME_DISPLAY_FMT) if isinstance(x, time) else str(x),
        return_type=str,
        when_used="json",
    ),
    WithJsonSchema({"type": "string"}, mode="serialization"),
]

# 自定义手机号类型
Telephone = Annotated[
    str,
    AfterValidator(lambda x: mobile_validator(x)),
    PlainSerializer(lambda x: x, return_type=str),
    WithJsonSchema({"type": "string"}, mode="serialization"),
]



def datetime_validator(value: str | datetime) -> datetime:
    """日期格式验证器。

    Args:
        value (str | datetime): 日期值。

    Returns:
        datetime: 格式化后的日期。

    Raises:
        ValueError: 日期格式无效时抛出。
    """
    try:
        if isinstance(value, str):
            return datetime.strptime(value, DATETIME_DISPLAY_FMT)
        if isinstance(value, datetime):
            return value
    except Exception:
        raise ValueError("无效的日期格式")


def date_validator(value: str | date) -> date:
    """日期格式验证器。

    Args:
        value (str | date): 日期值。

    Returns:
        date: 格式化后的日期。

    Raises:
        ValueError: 日期格式无效时抛出。
    """
    try:
        if isinstance(value, str):
            return datetime.strptime(value, DATE_DISPLAY_FMT).date()
        if isinstance(value, date):
            return value
    except Exception:
        raise ValueError("无效的日期格式")


def time_validator(value: str | time) -> time:
    """时间格式验证器。

    Args:
        value (str | time): 时间值。

    Returns:
        time: 格式化后的时间。

    Raises:
        ValueError: 时间格式无效时抛出。
    """
    try:
        if isinstance(value, str):
            return datetime.strptime(value, TIME_DISPLAY_FMT).time()
        if isinstance(value, time):
            return value
    except Exception:
        raise ValueError("无效的时间格式")


def mobile_validator(value: str | None) -> str | None:
    """手机号验证器。

    Args:
        value (str | None): 手机号。

    Returns:
        str | None: 验证后的手机号。

    Raises:
        ValueError: 手机号格式无效时抛出。
    """
    if not value:
        return value

    if len(value) != 11 or not value.isdigit():
        raise ValueError("手机号格式不正确")

    regex = r"^1(3\d|4[4-9]|5[0-35-9]|6[67]|7[013-8]|8[0-9]|9[0-9])\d{8}$"

    if not re.match(regex, value):
        raise ValueError("手机号格式不正确")

    return value


def validate_required_code(value: str | None) -> str:
    """必填编码校验：字母开头，总长 2–64，仅含字母/数字/下划线。

    Args:
        value (str | None): 编码。

    Returns:
        str: 去空白后的编码。

    Raises:
        ValueError: 为空或格式不合法。
    """
    if value is None or not str(value).strip():
        raise ValueError("编码不能为空")
    v = value.strip()
    if len(v) < 2 or len(v) > 64:
        raise ValueError("编码长度需在 2-64 个字符之间")
    if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", v):
        raise ValueError("编码需以字母开头，仅允许字母、数字、下划线")
    return v


def code_validator(value: str | None) -> str | None:
    """可选编码验证器（为空则跳过）。

    Args:
        value (str | None): 编码。

    Returns:
        str | None: 验证后的编码；未填写时返回 None。

    Raises:
        ValueError: 已填写但格式无效时抛出。
    """
    if not value:
        return value
    v = value.strip()
    if not v:
        return None
    if not re.match(r"^[A-Za-z][A-Za-z0-9_]{1,15}$", v):
        raise ValueError("编码需字母开头，允许字母/数字/下划线，长度2-16")
    return v


def menu_request_validator(data: Any) -> Any:
    """菜单请求数据验证器。

    Args:
        data (Any): 请求数据。

    Returns:
        Any: 验证后的请求数据。

    Raises:
        ValueError: 请求数据无效时抛出。
    """
    menu_types = {1: "目录", 2: "功能", 3: "权限", 4: "外链"}

    if data.type not in menu_types:
        raise ValueError(f"菜单类型必须为: {','.join(map(str, menu_types.keys()))}")

    def reject_fields(*fields: str) -> None:
        """拒绝不属于当前菜单类型的字段。

        Args:
            *fields: 当前菜单类型下必须为空的字段名。

        Raises:
            ValueError: 不允许的字段包含值。
        """
        labels = {
            "permission": "权限标识",
            "component_path": "组件路径",
            "redirect": "重定向地址",
            "link": "外链地址",
            "is_iframe": "嵌入 iframe",
            "route_name": "路由名称",
            "route_path": "路由路径",
        }
        for field in fields:
            value = getattr(data, field, None)
            if value not in (None, "", False):
                raise ValueError(f"{menu_types[data.type]}类型不允许填写{labels[field]}")

    if data.type in {1, 2, 4}:
        if not data.route_name:
            raise ValueError("路由名称不能为空")
        if not data.route_path:
            raise ValueError("路由路径不能为空")

    if data.type == 1:
        if not data.redirect:
            raise ValueError("目录类型必须填写重定向地址")
        reject_fields("permission", "component_path", "link", "is_iframe")
    elif data.type == 2:
        if not data.component_path:
            raise ValueError("菜单类型必须填写组件路径")
        if not data.permission:
            raise ValueError("菜单类型必须填写查询权限标识")
        reject_fields("link", "is_iframe")
    elif data.type == 3:
        if not data.permission:
            raise ValueError("按钮类型必须填写权限标识")
        reject_fields("route_name", "route_path", "component_path", "redirect", "link", "is_iframe")
    elif data.type == 4:
        if not data.link:
            raise ValueError("外链类型必须填写链接地址")
        reject_fields("permission", "component_path", "redirect")

    return data


STATUS_VALUES = frozenset({0, 1})

_ACCOUNT_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{1,31}$")


def status_validator(value: int | None) -> int | None:
    """状态校验：仅支持 0(正常)、1(禁用)，None 表示未提供。

    Args:
        value (int | None): 状态值。

    Returns:
        int | None: 原状态值。

    Raises:
        ValueError: 取值不在 0/1 内。
    """
    if value is not None and value not in STATUS_VALUES:
        raise ValueError("状态仅支持 0(正常) 或 1(禁用)")
    return value


def account_validator(value: str | None) -> str | None:
    """账号校验：字母开头，2-32 位，仅允许字母、数字、_ . -。

    Args:
        value (str | None): 账号。

    Returns:
        str | None: 去除首尾空白后的账号；未填写时原样返回。

    Raises:
        ValueError: 格式不合法。
    """
    if not value:
        return value
    normalized = value.strip()
    if not _ACCOUNT_PATTERN.match(normalized):
        raise ValueError("账号需以字母开头，2-32 位，仅允许字母、数字、_ . -")
    return normalized


# 状态字段统一类型：0(正常) / 1(禁用)
StatusInt = Annotated[int, AfterValidator(status_validator)]

# 账号字段统一类型
AccountStr = Annotated[str, AfterValidator(account_validator)]

PASSWORD_MIN_LENGTH = 6

PASSWORD_MAX_LENGTH = 128


def password_validator(value: str) -> str:
    """密码校验：6-128 位。

    Args:
        value (str): 密码明文。

    Returns:
        str: 原密码。

    Raises:
        ValueError: 长度不合法。
    """
    if len(value) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"密码长度不能少于 {PASSWORD_MIN_LENGTH} 位")
    if len(value) > PASSWORD_MAX_LENGTH:
        raise ValueError(f"密码长度不能超过 {PASSWORD_MAX_LENGTH} 位")
    return value


# 密码字段统一类型（创建、重置、修改密码共用同一条长度规则）
PasswordStr = Annotated[str, AfterValidator(password_validator)]
