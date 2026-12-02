from datetime import datetime

from fastapi import Query
from pydantic import BaseModel, Field, field_validator


class OnlineOutSchema(BaseModel):
    """在线用户公开会话响应模型。"""

    session_id: str = Field(..., description="会话编号")
    user_id: int = Field(..., description="用户ID")
    is_superuser: bool = Field(default=False, description="是否超管")
    user_status: int = Field(default=0, description="用户状态")
    name: str | None = Field(default=None, description="用户昵称")
    user_name: str | None = Field(default=None, description="登录账号")
    mobile: str | None = Field(default=None, description="手机号")
    email: str | None = Field(default=None, description="邮箱")
    avatar: str | None = Field(default=None, description="头像")
    ipaddr: str | None = Field(default=None, description="登录IP")
    login_location: str | None = Field(default=None, description="登录地点")
    os: str | None = Field(default=None, description="操作系统")
    browser: str | None = Field(default=None, description="浏览器")
    login_time: str | None = Field(default=None, description="登录时间")
    login_type: str | None = Field(default=None, description="登录方式")
    is_current: bool = Field(default=False, description="是否当前会话")


class OnlineOverviewSchema(BaseModel):
    """在线用户概览统计模型。"""

    online_sessions: int = Field(default=0, ge=0, description="当前在线会话数")
    online_users: int = Field(default=0, ge=0, description="当前在线用户数")
    today_login_count: int = Field(default=0, ge=0, description="今日登录总次数")
    today_unique_users: int = Field(default=0, ge=0, description="今日登录独立用户数")
    today_failed_count: int = Field(default=0, ge=0, description="今日登录失败次数")


class OnlineQueryParam:
    """在线用户列表查询参数。"""

    def __init__(
        self,
        name: str | None = Query(default=None, description="登录账号或昵称"),
        ipaddr: str | None = Query(default=None, description="登录IP地址"),
        login_location: str | None = Query(default=None, description="登录地点"),
    ) -> None:
        self.name = name
        self.ipaddr = ipaddr
        self.login_location = login_location


class OnlineDeleteSchema(BaseModel):
    """强制下线单条会话请求体。"""

    session_id: str = Field(..., min_length=1, max_length=128, description="会话编号")

    @field_validator("session_id")
    @classmethod
    def validate_session_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("会话编号不能为空")
        return stripped


class OnlineClearOutSchema(BaseModel):
    """批量强退结果模型。"""

    cleared_count: int = Field(default=0, ge=0, description="强制下线的会话数量")


class LoginRecordOutSchema(BaseModel):
    """最近登录记录响应模型（只读）。"""

    id: int = Field(..., description="日志ID")
    username: str = Field(..., description="登录账号")
    status: int = Field(..., description="登录状态(1成功 2失败)")
    login_ip: str | None = Field(default=None, description="登录IP")
    login_location: str | None = Field(default=None, description="登录地点")
    request_os: str | None = Field(default=None, description="操作系统")
    request_browser: str | None = Field(default=None, description="浏览器")
    msg: str | None = Field(default=None, description="提示信息")
    created_time: datetime = Field(..., description="登录时间")
