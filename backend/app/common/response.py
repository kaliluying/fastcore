import json
from collections.abc import Mapping
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from fastapi import status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app.common.constant import DATE_DISPLAY_FMT, DATETIME_DISPLAY_FMT, RET, TIME_DISPLAY_FMT

try:
    import orjson
except ImportError:  # pragma: no cover - 可选加速依赖降级到标准库 json
    orjson = None  # type: ignore[assignment]

# 裸 datetime/date/time（未走 Pydantic 的 dict 等）JSON 输出与 constant 中展示格式一致
_JSON_DATETIME_CUSTOM_ENCODER: dict[type[Any], Any] = {
    datetime: lambda d: d.strftime(DATETIME_DISPLAY_FMT),
    date: lambda d: d.strftime(DATE_DISPLAY_FMT),
    time: lambda t: t.strftime(TIME_DISPLAY_FMT),
}


def jsonable_response_content(content: Any) -> Any:
    return jsonable_encoder(content, custom_encoder=_JSON_DATETIME_CUSTOM_ENCODER)


def _orjson_default(obj: Any) -> Any:
    """在单次序列化遍历中处理 Pydantic 模型与日期时间展示格式。"""
    if isinstance(obj, BaseModel):
        return obj.model_dump()
    if isinstance(obj, datetime):
        return obj.strftime(DATETIME_DISPLAY_FMT)
    if isinstance(obj, date):
        return obj.strftime(DATE_DISPLAY_FMT)
    if isinstance(obj, time):
        return obj.strftime(TIME_DISPLAY_FMT)
    if isinstance(obj, (set, frozenset)):
        return list(obj)
    if isinstance(obj, Path):
        return str(obj)
    return jsonable_response_content(obj)


def _render_fast_json(content: Any) -> bytes:
    """优先使用 orjson 一步序列化响应体，避免多层 model_dump/jsonable_encoder/json.dumps 重复遍历。"""
    if orjson is not None:
        try:
            return orjson.dumps(
                content,
                default=_orjson_default,
                option=orjson.OPT_PASSTHROUGH_DATETIME | orjson.OPT_NON_STR_KEYS,
            )
        except TypeError:
            pass
    return json.dumps(
        jsonable_response_content(content),
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")


class ResponseSchema[T](BaseModel):
    """响应模型。"""

    code: int = Field(default=RET.OK.code, description="业务状态码")
    msg: str = Field(default=RET.OK.msg, description="响应消息")
    data: T | None = Field(default=None, description="响应数据")
    status_code: int = Field(default=status.HTTP_200_OK, description="HTTP状态码")
    success: bool = Field(default=True, description="操作是否成功")


class _FastJSONResponse(JSONResponse):
    """统一的高性能 JSON 响应基类。"""

    def render(self, content: Any) -> bytes:
        return _render_fast_json(content)


class SuccessResponse(_FastJSONResponse):
    """成功响应类。"""

    def __init__(
        self,
        data: Any | None = None,
        msg: str = RET.OK.msg,
        code: int = RET.OK.code,
        status_code: int = status.HTTP_200_OK,
        success: bool = True,
    ) -> None:
        """初始化成功响应类。

        Args:
            data (Any | None): 响应数据。
            msg (str): 响应消息。
            code (int): 业务状态码。
            status_code (int): HTTP 状态码。
            success (bool): 操作是否成功。
        """
        content = {
            "code": code,
            "msg": msg,
            "data": data,
            "status_code": status_code,
            "success": success,
        }
        super().__init__(content=content, status_code=status_code)
        self.headers["Content-Type"] = "application/json; charset=utf-8"


class ErrorResponse(_FastJSONResponse):
    """错误响应类。"""

    def __init__(
        self,
        data: Any = None,
        msg: str = RET.ERROR.msg,
        code: int = RET.ERROR.code,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        success: bool = False,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        """初始化错误响应类。

        Args:
            data (Any): 响应数据。
            msg (str): 响应消息。
            code (int): 业务状态码。
            status_code (int): HTTP 状态码。
            success (bool): 操作是否成功。
            headers (Mapping[str, str] | None): 可选 HTTP 响应头。
        """
        content = {
            "code": code,
            "msg": msg,
            "data": data,
            "status_code": status_code,
            "success": success,
        }
        super().__init__(content=content, status_code=status_code, headers=headers)
        self.headers["Content-Type"] = "application/json; charset=utf-8"


class StreamResponse(StreamingResponse):
    """流式响应类。"""

    def __init__(
        self,
        data: Any = None,
        status_code: int = status.HTTP_200_OK,
        headers: Mapping[str, str] | None = None,
        media_type: str | None = None,
        background: BackgroundTask | None = None,
    ) -> None:
        """初始化流式响应类。

        Args:
            data (Any): 响应数据。
            status_code (int): HTTP 状态码。
            headers (Mapping[str, str] | None): 响应头。
            media_type (str | None): 媒体类型。
            background (BackgroundTask | None): 后台任务。
        """
        super().__init__(
            content=data,
            status_code=status_code,
            media_type=media_type,  # 文件类型
            headers=headers,  # 文件名
            background=background,  # 文件大小
        )


class UploadFileResponse(FileResponse):
    """文件响应。"""

    def __init__(
        self,
        file_path: str,
        filename: str,
        media_type: str = "application/octet-stream",
        headers: Mapping[str, str] | None = None,
        background: BackgroundTask | None = None,
        status_code: int = 200,
    ) -> None:
        """初始化文件响应类。

        Args:
            file_path (str): 文件路径。
            filename (str): 文件名。
            media_type (str): 文件类型。
            headers (Mapping[str, str] | None): 响应头。
            background (BackgroundTask | None): 后台任务。
            status_code (int): HTTP 状态码。
        """
        super().__init__(
            path=file_path,
            status_code=status_code,
            headers=headers,
            media_type=media_type,
            background=background,
            filename=filename,
            stat_result=None,
            content_disposition_type="attachment",
        )
