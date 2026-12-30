import base64
import binascii
import hashlib
import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, NoReturn, cast
from urllib.parse import quote

from dotenv import dotenv_values
from pydantic import SecretStr, TypeAdapter, ValidationError, field_validator, model_validator
from pydantic_core import InitErrorDetails
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

from app.common.enums import EnvironmentEnum
from app.config.path_conf import BASE_DIR, ENV_DIR


class Settings(BaseSettings):
    """系统配置类。"""

    model_config = SettingsConfigDict(
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,  # 区分大小写
    )

    # ================================================= #
    # ******************* 项目环境 ****************** #
    # ================================================= #
    ENVIRONMENT: EnvironmentEnum = EnvironmentEnum.DEV

    LANGSMITH_TRACING: bool = False
    LANGSMITH_ENDPOINT: str = ""
    LANGSMITH_AGENT_ID: str = ""
    LANGSMITH_AGENT_ENVIRONMENT: str = ""
    LANGSMITH_API_KEY: SecretStr = SecretStr("")

    @field_validator("LANGSMITH_API_KEY", mode="before")
    @classmethod
    def redact_invalid_langsmith_api_key(cls, value: Any) -> Any:
        if isinstance(value, (str, SecretStr)):
            return value
        if isinstance(value, bytes):
            try:
                return bytes.decode(value, "utf-8")
            except UnicodeDecodeError:
                return []
        return []

    # ================================================= #
    # ******************* 服务器配置 ****************** #
    # ================================================= #
    SERVER_HOST: str = "0.0.0.0"  # 允许访问的IP地址
    SERVER_PORT: int = 8004  # 服务端口

    # ================================================= #
    # ******************* API文档配置 ****************** #
    # ================================================= #
    DEBUG: bool = False  # 调试模式
    TITLE: str = "FastCore"  # 文档标题
    VERSION: str = "0.1.0"  # 版本号
    DESCRIPTION: str = "单组织后台服务，提供 RBAC、系统配置、审计日志和核心 AI/RAG 能力。"
    SUMMARY: str = "管理接口"
    DOCS_URL: str = "/docs"  # Swagger UI路径
    REDOC_URL: str = "/redoc"  # ReDoc路径
    LJDOC_URL: str = "/ljdoc"  # LangJin UI路径
    ROOT_PATH: str = "/api/v1"  # API路由前缀

    # ================================================= #
    # ******************** 日志配置 ******************** #
    # ================================================= #
    LOGGER_LEVEL: str = "INFO"  # 日志级别

    # ================================================= #
    # ******************** 跨域配置 ******************** #
    # ================================================= #
    CORS_ORIGIN_ENABLE: bool = True  # 是否启用跨域
    ALLOW_ORIGINS: list[str] = ["http://127.0.0.1:5173", "http://localhost:5173"]  # 允许的域名列表
    ALLOW_METHODS: list[str] = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]  # 允许的HTTP方法
    ALLOW_HEADERS: list[str] = ["Authorization", "Content-Type", "X-Requested-With", "X-Auth-Client"]  # 允许的请求头
    ALLOW_CREDENTIALS: bool = True  # 允许携带 HttpOnly 刷新凭证 Cookie
    CORS_EXPOSE_HEADERS: list[str] = ["X-Request-ID"]

    # ================================================= #
    # ******************* 登录认证配置 ****************** #
    # ================================================= #
    SECRET_KEY: str = ""  # JWT密钥；生产环境必须显式配置
    ALGORITHM: str = "HS256"  # JWT算法
    # access_token 过期时间(秒) 30 分钟：泄露窗口短，靠滑动过期与 refresh_token 续期
    ACCESS_TOKEN_EXPIRE_SECONDS: int = 60 * 30
    REFRESH_TOKEN_EXPIRE_SECONDS: int = 60 * 60 * 12  # refresh_token过期时间(秒) 12 小时
    SESSION_MAX_LIFETIME_SECONDS: int = 60 * 60 * 24 * 7  # 单个登录会话绝对最大存活时间(秒) 7 天
    TOKEN_TYPE: str = "Bearer"  # token类型（RFC 6750 标准大小写）
    REFRESH_COOKIE_NAME: str = "fastcore_refresh_token"
    REFRESH_COOKIE_PATH: str = "/"
    REFRESH_COOKIE_DOMAIN: str = ""
    REFRESH_COOKIE_SAMESITE: Literal["lax", "strict", "none"] = "lax"
    REFRESH_COOKIE_SECURE: bool | None = None
    IP2REGION_DB_PATH: Path = BASE_DIR / "data" / "ip2region" / "ip2region_v4.xdb"  # 离线 IP 归属地库路径
    TOKEN_REQUEST_PATH_EXCLUDE: list[str] = ["api/v1/auth/login"]  # JWT / RBAC 路由白名单
    TOKEN_SLIDING_EXPIRE: bool = True  # 是否启用滑动过期(用户操作时自动续期)
    TRUSTED_PROXY_IPS: list[str] = []  # 仅这些反向代理网段的 X-Forwarded-For 才会被信任
    LOGIN_FAILURE_WINDOW_SECONDS: int = 15 * 60
    LOGIN_MAX_FAILURES: int = 5
    LOGIN_LOCK_SECONDS: int = 15 * 60
    LOGIN_IP_RATE_LIMITER_TIMES: int = 20
    LOGIN_IP_RATE_LIMITER_SECONDS: int = 900
    LOGIN_CAPTCHA_AFTER_FAILURES: int = 3

    # ================================================= #
    # ******************** 数据库配置 ******************* #
    # ================================================= #
    SQL_DB_ENABLE: bool = True  # 是否启用数据库
    DATABASE_ECHO: bool | Literal["debug"] = False  # 是否显示SQL日志
    ECHO_POOL: bool | Literal["debug"] = False  # 是否显示连接池日志
    POOL_SIZE: int = 10  # 连接池大小
    MAX_OVERFLOW: int = 20  # 最大溢出连接数
    POOL_TIMEOUT: int = 30  # 连接超时时间(秒)
    POOL_RECYCLE: int = 1800  # 连接回收时间(秒)
    POOL_USE_LIFO: bool = True  # 是否使用LIFO连接池
    POOL_PRE_PING: bool = True  # 是否开启连接预检
    FUTURE: bool = True  # 是否使用SQLAlchemy 2.0特性
    AUTOCOMMIT: bool = False  # 是否自动提交（映射 SQLAlchemy sessionmaker(autocommit=...)）
    AUTOFLUSH: bool = False  # 是否自动刷新（映射 SQLAlchemy sessionmaker(autoflush=...)）
    EXPIRE_ON_COMMIT: bool = False  # 是否在提交时过期

    # MySQL/PostgreSQL 用于正式运行；SQLite 仅供自动化测试使用
    DATABASE_TYPE: Literal["mysql", "postgresql", "sqlite"] = "mysql"
    DATABASE_HOST: str = "localhost"
    DATABASE_PORT: int | None = None
    DATABASE_USER: str = "root"
    DATABASE_PASSWORD: str = ""
    DATABASE_NAME: str = "fastcore"

    # ================================================= #
    # ******************** Redis配置 ******************* #
    # ================================================= #
    REDIS_ENABLE: bool = True  # 是否启用Redis
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_DB_NAME: int = 1
    REDIS_USER: str = ""
    REDIS_PASSWORD: str = ""
    REDIS_URL: str = ""  # 完整 Redis URL，优先级最高（redis://user:pass@host:port/db）

    # ================================================= #
    # ******************** 验证码配置 ******************* #
    # ================================================= #
    CAPTCHA_ENABLE: bool = False  # 是否启用验证码
    CAPTCHA_EXPIRE_SECONDS: int = 60 * 1  # 验证码过期时间(秒) 1分钟
    CAPTCHA_FONT_SIZE: int = 32  # 字体大小
    CAPTCHA_FONT_PATH: str = "static/assets/font/Arial.ttf"  # 字体路径

    # ================================================= #
    # ***************** 第三方 OAuth 登录（可选）********* #
    # ================================================= #
    # 回调异常时回跳的前端地址（与前端实际 /login 一致，含协议与端口）
    OAUTH_FRONTEND_FALLBACK: str = "http://127.0.0.1:5173/#/login"
    # OAuth 回调地址白名单（scheme://host[:port] 格式），空时仅允许 OAUTH_FRONTEND_FALLBACK 同源
    OAUTH_ALLOWED_REDIRECT_ORIGINS: list[str] = []
    OAUTH_GITHUB_CLIENT_ID: str = ""
    OAUTH_GITHUB_CLIENT_SECRET: str = ""
    OAUTH_GITEE_CLIENT_ID: str = ""
    OAUTH_GITEE_CLIENT_SECRET: str = ""
    OAUTH_WECHAT_OPEN_APP_ID: str = ""
    OAUTH_WECHAT_OPEN_APP_SECRET: str = ""
    OAUTH_QQ_APP_ID: str = ""
    OAUTH_QQ_APP_SECRET: str = ""

    # ================================================= #
    # ******************* 外部 HTTP（httpx）******************* #
    # ================================================= #
    HTTPX_DEFAULT_TIMEOUT: float = 10.0  # 对外请求默认超时（秒），见 app/common/httpx_defaults.py
    IP_LOCATION_ENABLE: bool = True  # 是否启用 IP 归属地查询（登录时对外发起 HTTP 请求）

    # ================================================= #
    # ********************* 日志配置 ******************* #
    # ================================================= #
    # 是否额外写入 JSON Lines（loguru ``serialize=True``，与控制台/info.log 同源，便于日志平台采集）
    LOG_JSON_FILE_ENABLE: bool = False
    LOG_JSON_FILE_NAME: str = "app.jsonl"  # 相对 LOG_DIR
    LOG_JSON_RETENTION_DAYS: int = 7  # JSON 文件保留天数（通常比文本日志短）

    OPERATION_LOG_RECORD: bool = True  # 是否记录操作日志
    IGNORE_OPERATION_FUNCTION: list[str] = [
        "get_captcha_for_login",
        "upload_analyze_controller",
    ]  # 忽略记录的函数
    OPERATION_RECORD_METHOD: list[str] = [
        "POST",
        "PUT",
        "PATCH",
        "DELETE",
        "HEAD",
        "OPTIONS",
    ]  # 需要记录的请求方法

    # ================================================= #
    # ******************* Gzip压缩配置 ******************* #
    # ================================================= #
    GZIP_ENABLE: bool = True  # 是否启用Gzip
    GZIP_MIN_SIZE: int = 1000  # 最小压缩大小(字节)
    GZIP_COMPRESS_LEVEL: int = 4  # 压缩级别(1-9)，4 兼顾压缩比与 CPU 延迟

    # ================================================= #
    # ***************** 安全响应头配置 ***************** #
    # ================================================= #
    HSTS_ENABLE: bool = False  # 是否启用 HSTS（生产环境建议 True，开发环境 False）

    # ================================================= #
    # ***************** 静态文件配置 ***************** #
    # ================================================= #
    STATIC_ENABLE: bool = True  # 是否启用静态文件
    STATIC_URL: str = "/static"  # 访问路由
    STATIC_DIR: str = "static"  # 目录名
    STATIC_ROOT: Path = BASE_DIR.joinpath(STATIC_DIR)  # 绝对路径

    # ================================================= #
    # ***************** 动态文件配置 ***************** #
    # ================================================= #
    UPLOAD_FILE_PATH: Path = BASE_DIR / "storage" / "upload"  # 私有上传目录，不挂载到静态文件
    UPLOAD_MACHINE: str = "A"  # 上传机器标识
    ALLOWED_EXTENSIONS: list[str] = [  # 允许的文件类型
        ".gif",
        ".jpg",
        ".jpeg",
        ".png",
        ".ico",
        ".xls",
        ".xlsx",
    ]
    MAX_FILE_SIZE: int = 10 * 1024 * 1024  # 最大文件大小(10MB)

    # ================================================= #
    # ***************** Swagger配置 ***************** #
    # ================================================= #
    SWAGGER_CSS_URL: str = "static/swagger/swagger-ui/swagger-ui.css"
    SWAGGER_JS_URL: str = "static/swagger/swagger-ui/swagger-ui-bundle.js"
    REDOC_JS_URL: str = "static/swagger/redoc/bundles/redoc.standalone.js"
    FAVICON_URL: str = "static/image/favicon.ico"

    # ================================================= #
    # ******************* 请求限制配置 ****************** #
    # ================================================= #
    REQUEST_LIMITER_REDIS_PREFIX: str = "fastcore:request_limiter:"
    RATE_LIMITER_TIMES: int = 200
    RATE_LIMITER_SECONDS: int = 10

    # ================================================= #
    # ******************* 重构配置 ******************* #
    # ================================================= #
    @property
    def MIDDLEWARE_LIST(self) -> list[str | None]:
        # 中间件列表（注册时逆序叠加：下列第一项在列表中最前，最终位于最外层，优先生效）
        # 中间件执行顺序（从外到内）：
        #   CORS → RequestLog → SecurityHeaders → GZip → CorrelationId → 业务路由
        MIDDLEWARES: list[str | None] = [
            "app.core.middlewares.CustomCORSMiddleware" if self.CORS_ORIGIN_ENABLE else None,
            "app.core.middlewares.RequestLogMiddleware" if self.OPERATION_LOG_RECORD else None,
            "app.core.middlewares.CustomGZipMiddleware" if self.GZIP_ENABLE else None,
            "app.core.middlewares.SecurityHeadersMiddleware",  # 安全响应头
            "app.core.middlewares.CorrelationIdMiddleware",  # 请求上下文
        ]
        return MIDDLEWARES

    @property
    def EVENT_LIST(self) -> list[str | None]:
        EVENTS: list[str | None] = [
            "app.core.database.redis_connect" if self.REDIS_ENABLE else None,
        ]
        return EVENTS

    @property
    def ASYNC_DB_URI(self) -> str:
        if self.DATABASE_TYPE == "postgresql":
            return URL.create(
                "postgresql+asyncpg",
                username=self.DATABASE_USER,
                password=self.DATABASE_PASSWORD,
                host=self.DATABASE_HOST,
                port=self.DATABASE_PORT or 5432,
                database=self.DATABASE_NAME,
            ).render_as_string(hide_password=False)
        if self.DATABASE_TYPE == "mysql":
            return URL.create(
                "mysql+asyncmy",
                username=self.DATABASE_USER,
                password=self.DATABASE_PASSWORD,
                host=self.DATABASE_HOST,
                port=self.DATABASE_PORT or 3306,
                database=self.DATABASE_NAME,
                query={"charset": "utf8mb4"},
            ).render_as_string(hide_password=False)
        return f"sqlite+aiosqlite:///{self.DATABASE_NAME}.db"

    @property
    def DB_URI(self) -> str:
        if self.DATABASE_TYPE == "postgresql":
            return URL.create(
                "postgresql+psycopg",
                username=self.DATABASE_USER,
                password=self.DATABASE_PASSWORD,
                host=self.DATABASE_HOST,
                port=self.DATABASE_PORT or 5432,
                database=self.DATABASE_NAME,
            ).render_as_string(hide_password=False)
        if self.DATABASE_TYPE == "mysql":
            return URL.create(
                "mysql+pymysql",
                username=self.DATABASE_USER,
                password=self.DATABASE_PASSWORD,
                host=self.DATABASE_HOST,
                port=self.DATABASE_PORT or 3306,
                database=self.DATABASE_NAME,
                query={"charset": "utf8mb4"},
            ).render_as_string(hide_password=False)
        return f"sqlite:///{self.DATABASE_NAME}.db"

    @property
    def REDIS_URI(self) -> str:
        if self.REDIS_URL.strip():
            return self.REDIS_URL.strip()
        user = quote(self.REDIS_USER, safe="")
        password = quote(self.REDIS_PASSWORD, safe="")
        return f"redis://{user}:{password}@{self.REDIS_HOST}:{self.REDIS_PORT}/{self.REDIS_DB_NAME}"

    @property
    def FASTAPI_CONFIG(self) -> dict[str, Any]:
        return {
            "debug": self.DEBUG,
            "title": self.TITLE,
            "version": self.VERSION,
            "description": self.DESCRIPTION,
            "summary": self.SUMMARY,
            "docs_url": None,
            "redoc_url": None,
            "root_path": self.ROOT_PATH,
            "responses": {
                200: {"description": "成功"},
                400: {"description": "请求参数错误"},
                401: {"description": "未认证"},
                403: {"description": "未授权"},
                404: {"description": "资源不存在"},
                422: {"description": "请求参数验证错误"},
                500: {"description": "服务器内部错误"},
            },
        }

    @model_validator(mode="after")
    def validate_security_settings(self) -> "Settings":
        """在应用启动前拒绝缺失或不安全的 JWT 配置。

        Returns:
            已校验的配置实例。

        Raises:
            ValidationError: JWT 密钥缺失，或生产环境密钥长度不足/使用了 SQLite。
        """
        if not self.SECRET_KEY.strip():
            _raise_security_validation_error(
                self.__class__.__name__,
                "SECRET_KEY",
                "必须通过 SECRET_KEY 配置 JWT 密钥",
                "",
            )
        if self.ENVIRONMENT == EnvironmentEnum.PROD and len(self.SECRET_KEY) < 32:
            _raise_security_validation_error(
                self.__class__.__name__,
                "SECRET_KEY",
                "生产环境必须通过 SECRET_KEY 配置至少 32 个字符的 JWT 密钥",
                "***",
            )
        if self.ENVIRONMENT == EnvironmentEnum.PROD and self.DATABASE_TYPE == "sqlite":
            _raise_security_validation_error(
                self.__class__.__name__,
                "DATABASE_TYPE",
                "生产环境必须使用 MySQL 或 PostgreSQL，SQLite 仅用于测试",
                self.DATABASE_TYPE,
            )
        if not self.UPLOAD_FILE_PATH.is_absolute():
            self.UPLOAD_FILE_PATH = BASE_DIR / self.UPLOAD_FILE_PATH
        if self.ENVIRONMENT == EnvironmentEnum.PROD:
            # 生产环境不允许通过环境变量误关掉基础登录挑战和 HSTS。
            self.CAPTCHA_ENABLE = True
            self.HSTS_ENABLE = True
        return self


def _raise_security_validation_error(
    cls_name: str,
    field: str,
    message: str,
    input_value: Any,
) -> NoReturn:
    raise ValidationError.from_exception_data(
        cls_name,
        [
            InitErrorDetails(
                type="value_error",
                loc=(field,),
                input=input_value,
                ctx={"error": ValueError(message)},
            )
        ],
    )


_LANGSMITH_ENV_FILE_EXPORTS_ENV = "FASTCORE_LANGSMITH_ENV_FILE_EXPORTS"
_LANGSMITH_ENV_FILE_EXPORTS: dict[str, tuple[str, str | None]] = {}
_LANGSMITH_ENV_NAMES = {
    "LANGSMITH_TRACING",
    "LANGSMITH_TRACING_V2",
    "LANGSMITH_ENDPOINT",
    "LANGSMITH_AGENT_ID",
    "LANGSMITH_AGENT_ENVIRONMENT",
    "LANGSMITH_API_KEY",
}


def _encode_export_previous(previous: str | None) -> str:
    if previous is None:
        return "n"
    return "s" + base64.urlsafe_b64encode(previous.encode("utf-8")).decode("ascii")


def _decode_export_previous(encoded: str) -> tuple[bool, str | None]:
    if encoded == "n":
        return True, None
    if encoded.startswith("s"):
        payload = encoded[1:]
        try:
            raw = base64.urlsafe_b64decode(payload.encode("ascii"))
            if base64.urlsafe_b64encode(raw).decode("ascii") != payload:
                return False, None
            return True, raw.decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            return False, None
    return False, None


def _serialize_env_file_exports(exports: dict[str, tuple[str, str | None]]) -> str:
    return ",".join(
        f"{name}:{hashlib.sha256(value.encode()).hexdigest()}:{_encode_export_previous(previous)}"
        for name, (value, previous) in exports.items()
    )


def _clear_env_file_exports() -> None:
    exports = tuple(_LANGSMITH_ENV_FILE_EXPORTS.items())
    _LANGSMITH_ENV_FILE_EXPORTS.clear()
    if not exports:
        for item in os.environ.get(_LANGSMITH_ENV_FILE_EXPORTS_ENV, "").split(","):
            name, separator, metadata = item.partition(":")
            digest, separator2, encoded_previous = metadata.partition(":")
            value = os.environ.get(name)
            if (
                separator
                and separator2
                and name in _LANGSMITH_ENV_NAMES
                and value is not None
                and hashlib.sha256(value.encode()).hexdigest() == digest
            ):
                decoded_ok, previous = _decode_export_previous(encoded_previous)
                if decoded_ok:
                    exports += ((name, (value, previous)),)
    for name, (value, previous) in exports:
        if os.environ.get(name) == value:
            if previous is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = previous
    os.environ.pop(_LANGSMITH_ENV_FILE_EXPORTS_ENV, None)


def _pick_tracing_value(sdk_value: str | None, legacy_value: str | None) -> tuple[bool, str | None]:
    if sdk_value is None and legacy_value is None:
        return False, None
    if sdk_value is not None and sdk_value.strip():
        return True, sdk_value.strip()
    if legacy_value is not None and legacy_value.strip():
        return True, legacy_value.strip()
    return True, ""


def _sdk_env_tracing_enabled() -> bool:
    for name in ("LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING", "LANGCHAIN_TRACING"):
        value = os.environ.get(name)
        if value is not None and value.strip() != "":
            return value == "true"
    return False


def _load_settings(env_file: Path) -> Settings:
    _clear_env_file_exports()
    file_settings = dotenv_values(env_file)
    process_tracing = os.environ.get("LANGSMITH_TRACING")
    process_sdk_tracing = os.environ.get("LANGSMITH_TRACING_V2")
    file_tracing = (
        ""
        if "LANGSMITH_TRACING" in file_settings and file_settings["LANGSMITH_TRACING"] is None
        else file_settings.get("LANGSMITH_TRACING")
    )
    file_sdk_tracing = (
        ""
        if "LANGSMITH_TRACING_V2" in file_settings and file_settings["LANGSMITH_TRACING_V2"] is None
        else file_settings.get("LANGSMITH_TRACING_V2")
    )
    process_explicit, process_value = _pick_tracing_value(process_sdk_tracing, process_tracing)
    file_explicit, file_value = _pick_tracing_value(file_sdk_tracing, file_tracing)
    if process_explicit:
        tracing_is_explicit, tracing_value = True, process_value
    elif file_explicit:
        tracing_is_explicit, tracing_value = True, file_value
    else:
        tracing_is_explicit, tracing_value = False, None

    settings_kwargs: dict[str, Any] = {"_env_file": env_file}
    if tracing_is_explicit:
        settings_kwargs["LANGSMITH_TRACING"] = (
            False
            if tracing_value is None or not tracing_value.strip()
            else TypeAdapter(bool).validate_python(tracing_value.strip())
        )
    settings = Settings(**cast("Any", settings_kwargs))

    if tracing_is_explicit:
        tracing = str(settings.LANGSMITH_TRACING).lower()
        if process_tracing is None and not process_explicit:
            os.environ["LANGSMITH_TRACING"] = tracing
            _LANGSMITH_ENV_FILE_EXPORTS["LANGSMITH_TRACING"] = (tracing, None)
        if process_sdk_tracing is None:
            if (
                not process_explicit
                or _sdk_env_tracing_enabled() != settings.LANGSMITH_TRACING
                or process_tracing != tracing
            ):
                os.environ["LANGSMITH_TRACING_V2"] = tracing
                _LANGSMITH_ENV_FILE_EXPORTS["LANGSMITH_TRACING_V2"] = (tracing, None)
        elif _sdk_env_tracing_enabled() != settings.LANGSMITH_TRACING:
            os.environ["LANGSMITH_TRACING_V2"] = tracing
            _LANGSMITH_ENV_FILE_EXPORTS["LANGSMITH_TRACING_V2"] = (tracing, process_sdk_tracing)
    for name, value in (
        ("LANGSMITH_ENDPOINT", settings.LANGSMITH_ENDPOINT),
        ("LANGSMITH_AGENT_ID", settings.LANGSMITH_AGENT_ID),
        ("LANGSMITH_AGENT_ENVIRONMENT", settings.LANGSMITH_AGENT_ENVIRONMENT),
        ("LANGSMITH_API_KEY", settings.LANGSMITH_API_KEY.get_secret_value()),
    ):
        if name not in os.environ and value:
            os.environ[name] = value
            _LANGSMITH_ENV_FILE_EXPORTS[name] = (value, None)
    if _LANGSMITH_ENV_FILE_EXPORTS:
        os.environ[_LANGSMITH_ENV_FILE_EXPORTS_ENV] = _serialize_env_file_exports(_LANGSMITH_ENV_FILE_EXPORTS)
    langsmith_utils = sys.modules.get("langsmith.utils")
    if langsmith_utils is not None:
        langsmith_utils.get_env_var.cache_clear()
    return settings


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    env = os.getenv("ENVIRONMENT")
    env_file = ENV_DIR / f".env.{env}" if env else ENV_DIR / ".env"
    return _load_settings(env_file)


settings = get_settings()
