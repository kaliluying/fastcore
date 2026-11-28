from dataclasses import dataclass
from urllib.parse import urlparse

from fastapi import Query
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from app.api.v1.module_platform.menu.schema import MenuTreeOutSchema
from app.api.v1.module_system.role.schema import RoleOutSchema
from app.core.base_params import BaseQueryParam, UserByQueryParam
from app.core.base_schema import BaseSchema, UserBySchema
from app.core.validator import email_validator, mobile_validator


class CurrentUserUpdateSchema(BaseModel):
    """基础用户信息。"""

    name: str | None = Field(default=None, max_length=32, description="名称")
    mobile: str | None = Field(default=None, max_length=11, description="手机号")
    email: EmailStr | None = Field(default=None, description="邮箱")
    gender: str | None = Field(default=None, max_length=1, description="性别(0:男 1:女 2:未知)")
    avatar: str | None = Field(default=None, max_length=255, description="头像")

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("姓名不能为空")
        return normalized

    @field_validator("mobile")
    @classmethod
    def validate_mobile(cls, value: str | None):
        """校验手机号格式。"""
        return mobile_validator(value)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None):
        """校验邮箱格式。"""
        if not value:
            return value
        return email_validator(value)

    @field_validator("gender")
    @classmethod
    def validate_gender(cls, value: str | None):
        """校验性别：仅支持 0(男)、1(女)、2(未知)。"""
        if value and value not in {"0", "1", "2"}:
            raise ValueError("性别仅支持 0(男)、1(女)、2(未知)")
        return value

    @field_validator("avatar")
    @classmethod
    def validate_avatar(cls, value: str | None):
        """校验头像地址为合法的 HTTP/HTTPS URL 或根相对路径。"""
        if not value:
            return value
        parsed = urlparse(value)
        is_absolute_url = parsed.scheme in ("http", "https") and bool(parsed.netloc)
        is_root_relative = (
            value.startswith("/")
            and not value.startswith("//")
            and "\\" not in value
            and parsed.scheme == ""
            and not parsed.netloc
            and not any(char.isspace() or ord(char) < 32 for char in value)
        )
        if is_absolute_url or is_root_relative:
            return value
        raise ValueError("头像地址需为有效的 HTTP/HTTPS URL 或根相对路径")

    @model_validator(mode="after")
    def check_model(self):
        """校验基础用户信息长度约束。"""
        if self.name and len(self.name) > 32:
            raise ValueError("名称长度不能超过 32 个字符")
        return self


class UserChangePasswordSchema(BaseModel):
    """修改密码。"""

    old_password: str = Field(..., min_length=6, max_length=128, description="旧密码")
    new_password: str = Field(..., min_length=6, max_length=128, description="新密码")

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: str):
        """校验新密码：6-128 位。"""
        if len(value) < 6:
            raise ValueError("新密码长度不能少于 6 位")
        if len(value) > 128:
            raise ValueError("新密码长度不能超过 128 位")
        return value


class ResetPasswordSchema(BaseModel):
    """重置密码。"""

    id: int = Field(default=0, description="主键ID（已弃用，由路径参数传入）")
    password: str = Field(..., min_length=6, max_length=128, description="新密码")

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str):
        """校验新密码：6-128 位。"""
        if len(value) < 6:
            raise ValueError("新密码长度不能少于 6 位")
        if len(value) > 128:
            raise ValueError("新密码长度不能超过 128 位")
        return value


class UserCreateSchema(CurrentUserUpdateSchema):
    """新增用户。"""

    username: str | None = Field(default=None, max_length=32, description="用户名")
    password: str | None = Field(default=None, min_length=6, max_length=128, description="密码")
    status: int = Field(default=0, ge=0, le=1, description="状态(0:启动 1:停用)")
    description: str | None = Field(default=None, max_length=255, description="备注")
    is_superuser: bool | None = Field(default=False, description="是否超管")
    role_ids: list[int] | None = Field(default=[], description="角色ID列表")

    @field_validator("status")
    @classmethod
    def validate_status(cls, value: int):
        """校验状态：仅支持 0(正常)、1(禁用)。"""
        if value not in {0, 1}:
            raise ValueError("状态仅支持 0(正常) 或 1(禁用)")
        return value

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str | None):
        """校验账号：字母开头，2-32 位。"""
        if not value:
            return value
        v = value.strip()
        import re

        if not re.match(r"^[A-Za-z][A-Za-z0-9_.-]{1,31}$", v):
            raise ValueError("账号需以字母开头，2-32 位，仅允许字母、数字、_ . -")
        return v

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str | None):
        """校验密码：6-128 位。"""
        if value and len(value) < 6:
            raise ValueError("密码长度不能少于 6 位")
        if value and len(value) > 128:
            raise ValueError("密码长度不能超过 128 位")
        return value


class UserUpdateSchema(CurrentUserUpdateSchema):
    """更新。"""

    model_config = ConfigDict(from_attributes=True)

    username: str | None = Field(default=None, max_length=32, description="用户名")
    status: int | None = Field(default=None, ge=0, le=1, description="状态(0:启动 1:停用)")
    description: str | None = Field(default=None, max_length=255, description="备注")
    role_ids: list[int] | None = Field(default=[], description="角色ID列表")

    @field_validator("status")
    @classmethod
    def validate_status(cls, value: int | None):
        """校验状态：仅支持 0(正常)、1(禁用)。"""
        if value is not None and value not in {0, 1}:
            raise ValueError("状态仅支持 0(正常) 或 1(禁用)")
        return value

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str | None):
        """校验账号：字母开头，2-32 位。"""
        if not value:
            return value
        v = value.strip()
        import re

        if not re.match(r"^[A-Za-z][A-Za-z0-9_.-]{1,31}$", v):
            raise ValueError("账号需以字母开头，2-32 位，仅允许字母、数字、_ . -")
        return v


class UserOutSchema(UserUpdateSchema, BaseSchema, UserBySchema):
    """响应。"""

    model_config = ConfigDict(arbitrary_types_allowed=True, from_attributes=True)

    username: str | None = Field(default=None, max_length=32, description="用户名")

    gitee_login: str | None = Field(default=None, max_length=32, description="Gitee登录")
    github_login: str | None = Field(default=None, max_length=32, description="Github登录")
    wx_login: str | None = Field(default=None, max_length=32, description="微信登录")
    qq_login: str | None = Field(default=None, max_length=32, description="QQ登录")
    roles: list[RoleOutSchema] | None = Field(default=[], description="角色")
    menus: list[MenuTreeOutSchema] | None = Field(default=[], description="菜单")
    permissions: list[str] = Field(default_factory=list, description="权限标识列表")
    modules: list[str] = Field(default_factory=list, description="当前环境已注册的业务模块")


@dataclass
class UserQueryParam(BaseQueryParam, UserByQueryParam):
    """用户管理查询参数（继承标准 Mixin）。

    支持：
    - 时间范围（BaseQueryParam）
    - 创建人/更新人筛选（UserByQueryParam）
    - 业务字段：用户名、名称、手机号、邮箱、状态
    """

    username: str | None = Query(None, description="用户名")
    name: str | None = Query(None, description="名称")
    mobile: str | None = Query(None, description="手机号", pattern=r"^1[3-9]\d{9}$")
    email: str | None = Query(
        None,
        description="邮箱",
        pattern=r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$",
    )
    status: int | None = Query(None, description="是否可用")

    def __post_init__(self) -> None:
        self.username = ("like", self.username)
        self.name = ("like", self.name)
        if self.mobile:
            self.mobile = ("like", self.mobile)
        if self.email:
            self.email = ("like", self.email)
        if self.status:
            self.status = ("eq", self.status)
