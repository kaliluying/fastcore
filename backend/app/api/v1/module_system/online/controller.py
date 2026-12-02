from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from redis.asyncio.client import Redis

from app.common.request import paginate
from app.common.response import ResponseSchema, SuccessResponse
from app.core.base_params import PaginationQueryParam
from app.core.base_schema import AuthSchema, PageResultSchema
from app.core.dependencies import AuthPermission, get_current_user, redis_getter
from app.core.router_class import OperationLogRoute
from app.core.security import clear_refresh_cookie

from .schema import (
    LoginRecordOutSchema,
    OnlineClearOutSchema,
    OnlineDeleteSchema,
    OnlineOutSchema,
    OnlineOverviewSchema,
    OnlineQueryParam,
)
from .service import OnlineService

OnlineRouter = APIRouter(route_class=OperationLogRoute, prefix="/online", tags=["系统管理", "在线用户"])


@OnlineRouter.get(
    "/list",
    summary="获取在线用户列表",
    response_model=ResponseSchema[PageResultSchema[OnlineOutSchema]],
)
async def get_online_list_controller(
    page: Annotated[PaginationQueryParam, Depends()],
    search: Annotated[OnlineQueryParam, Depends()],
    auth: Annotated[AuthSchema, Depends(AuthPermission(["module_system:online:query"]))],
    redis: Annotated[Redis, Depends(redis_getter)],
) -> JSONResponse:
    items = await OnlineService.get_online_list(
        redis=redis,
        search=search,
        db=auth.db,
        current_session_id=auth.session_id,
    )
    result = paginate(
        data_list=items,
        page_no=page.page_no,
        page_size=page.page_size,
    )
    return SuccessResponse(data=result, msg="获取在线用户列表成功")


@OnlineRouter.get(
    "/overview",
    summary="获取在线用户概览统计",
    response_model=ResponseSchema[OnlineOverviewSchema],
)
async def get_online_overview_controller(
    auth: Annotated[AuthSchema, Depends(AuthPermission(["module_system:online:query"]))],
    redis: Annotated[Redis, Depends(redis_getter)],
) -> JSONResponse:
    if auth.db is None:
        raise RuntimeError("在线概览查询缺少数据库会话")
    data = await OnlineService.get_overview(db=auth.db, redis=redis)
    return SuccessResponse(data=data, msg="获取在线概览成功")


@OnlineRouter.get(
    "/login-records",
    summary="分页获取登录记录",
    response_model=ResponseSchema[PageResultSchema[LoginRecordOutSchema]],
)
async def get_login_records_controller(
    page: Annotated[PaginationQueryParam, Depends()],
    auth: Annotated[AuthSchema, Depends(AuthPermission(["module_system:online:query"]))],
    username: Annotated[str | None, Query(description="用户名")] = None,
) -> JSONResponse:
    if auth.db is None:
        raise RuntimeError("登录记录查询缺少数据库会话")
    items, total = await OnlineService.get_login_records(
        db=auth.db,
        page_no=page.page_no,
        page_size=page.page_size,
        username=username,
    )
    result = PageResultSchema[LoginRecordOutSchema](
        page_no=page.page_no,
        page_size=page.page_size,
        total=total,
        has_next=page.page_no * page.page_size < total,
        items=items,
    )
    return SuccessResponse(data=result, msg="获取登录记录成功")


@OnlineRouter.get(
    "/current",
    summary="获取当前用户的在线会话",
    response_model=ResponseSchema[list[OnlineOutSchema]],
)
async def get_current_online_controller(
    auth: Annotated[AuthSchema, Depends(get_current_user)],
    redis: Annotated[Redis, Depends(redis_getter)],
) -> JSONResponse:
    user = auth.get_user()
    if user is None:
        return SuccessResponse(data=[], msg="获取当前用户在线会话成功")
    sessions = await OnlineService.get_current_user_sessions(
        redis=redis,
        user_id=user.id,
        db=auth.db,
        current_session_id=auth.session_id,
    )
    return SuccessResponse(data=sessions, msg="获取当前用户在线会话成功")


@OnlineRouter.delete(
    "/current",
    summary="下线当前用户的指定设备会话",
    response_model=ResponseSchema[None],
)
async def delete_current_online_controller(
    data: OnlineDeleteSchema,
    auth: Annotated[AuthSchema, Depends(get_current_user)],
    redis: Annotated[Redis, Depends(redis_getter)],
) -> JSONResponse:
    user = auth.get_user()
    if user is None:
        response = SuccessResponse(msg="会话已下线")
        clear_refresh_cookie(response)
        return response
    await OnlineService.delete_current_user_session(
        redis=redis,
        user_id=user.id,
        session_id=data.session_id,
    )
    response = SuccessResponse(msg="设备下线成功")
    if data.session_id == auth.session_id:
        clear_refresh_cookie(response)
    return response


@OnlineRouter.delete(
    "/delete",
    summary="强制下线",
    response_model=ResponseSchema[None],
)
async def delete_online_controller(
    data: OnlineDeleteSchema,
    auth: Annotated[AuthSchema, Depends(AuthPermission(["module_system:online:delete"]))],
    redis: Annotated[Redis, Depends(redis_getter)],
) -> JSONResponse:
    await OnlineService.delete_online(redis=redis, session_id=data.session_id)
    response = SuccessResponse(msg="强制下线成功")
    if data.session_id == auth.session_id:
        clear_refresh_cookie(response)
    return response


@OnlineRouter.delete(
    "/clear",
    summary="批量强制下线在线用户",
    response_model=ResponseSchema[OnlineClearOutSchema],
)
async def clear_online_controller(
    auth: Annotated[AuthSchema, Depends(AuthPermission(["module_system:online:delete"]))],
    redis: Annotated[Redis, Depends(redis_getter)],
    exclude_current: Annotated[bool, Query(description="是否保留当前会话")] = True,
) -> JSONResponse:
    cleared_count = await OnlineService.clear_online(
        redis=redis,
        exclude_session_id=auth.session_id if exclude_current else None,
    )
    response = SuccessResponse(data=OnlineClearOutSchema(cleared_count=cleared_count), msg="强制下线完成")
    if not exclude_current:
        clear_refresh_cookie(response)
    return response
