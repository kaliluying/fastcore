from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Body,
    Depends,
    Form,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse, JSONResponse

from app.common.response import ResponseSchema, SuccessResponse, UploadFileResponse
from app.core.base_schema import UploadResponseSchema
from app.core.dependencies import AuthPermission
from app.core.router_class import OperationLogRoute

from .service import FileService

FileRouter = APIRouter(route_class=OperationLogRoute, prefix="/file", tags=["公共模块", "文件管理"])


@FileRouter.post(
    "/upload",
    summary="上传文件",
    response_model=ResponseSchema[UploadResponseSchema],
    dependencies=[Depends(AuthPermission(["module_common:file:upload"]))],
)
async def upload_controller(
    file: UploadFile,
    request: Request,
    upload_type: Annotated[
        Literal["file", "avatar", "resource"] | None,
        Query(description="上传类型: file=通用文件, avatar=头像, resource=监控资源"),
    ] = "file",
    target_path: Annotated[str | None, Form(description="目标目录路径（仅 resource 类型支持）")] = None,
) -> JSONResponse:
    base_url = str(request.base_url).rstrip("/")
    root_path = request.scope.get("root_path", "").rstrip("/")
    if root_path and not base_url.endswith(root_path):
        base_url += root_path
    result = await FileService.upload_service(
        base_url=f"{base_url}/",
        file=file,
        upload_type=upload_type or "file",
        target_path=target_path,
    )
    return SuccessResponse(data=result, msg="上传文件成功")


@FileRouter.post(
    "/download",
    summary="下载文件",
    dependencies=[Depends(AuthPermission(["module_common:file:download"]))],
)
async def download_controller(
    file_path: Annotated[str, Body(embed=True, description="文件路径")],
) -> FileResponse:
    result = await FileService.download_service(file_path=file_path)
    return UploadFileResponse(file_path=result.file_path, filename=result.file_name)


@FileRouter.get(
    "/private-upload/{relative_path:path}",
    summary="预览私有文件",
    dependencies=[Depends(AuthPermission(["module_common:file:download"]))],
    response_class=FileResponse,
)
async def private_upload_preview_controller(relative_path: str) -> FileResponse:
    """仅向具有下载权限的用户返回私有上传文件。"""
    file_path, media_type = await FileService.preview_service(relative_path)
    return FileResponse(
        path=file_path,
        media_type=media_type,
        headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"},
    )


@FileRouter.get(
    "/public-upload/{relative_path:path}",
    summary="预览公开图片",
    response_class=FileResponse,
)
async def public_upload_preview_controller(relative_path: str) -> FileResponse:
    """匿名访问仅返回经过校验的头像图片。"""
    file_path, media_type = await FileService.preview_service(relative_path, public_images_only=True)
    return FileResponse(
        path=file_path,
        media_type=media_type,
        headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"},
    )
