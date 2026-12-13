from app.core.base_crud import CRUDBase
from app.core.base_schema import AuthSchema, PageResultSchema
from app.core.exceptions import CustomException

from .model import LoginLogModel, OperationLogModel
from .schema import (
    LoginLogCreateSchema,
    LoginLogDetailOutSchema,
    LoginLogOutSchema,
    LoginLogQueryParam,
    OperationLogCreateSchema,
    OperationLogDetailOutSchema,
    OperationLogOutSchema,
    OperationLogQueryParam,
)


class LoginLogService:
    """登录日志管理服务。"""

    def __init__(self, auth: AuthSchema) -> None:
        self.auth = auth
        self.crud = CRUDBase[LoginLogModel, LoginLogCreateSchema, None](model=LoginLogModel, auth=auth)

    async def detail(self, id: int) -> LoginLogDetailOutSchema:
        return await self.crud.get_or_404(id=id, out_schema=LoginLogDetailOutSchema)

    async def page(
        self,
        page_no: int,
        page_size: int,
        search: LoginLogQueryParam | None = None,
        order_by: list[dict[str, str]] | None = None,
    ) -> PageResultSchema:
        return await self.crud.page(
            offset=(page_no - 1) * page_size,
            limit=page_size,
            order_by=order_by or [{"updated_time": "desc"}],
            search=vars(search) if search else None,
            out_schema=LoginLogOutSchema,
        )

    async def create(self, data: LoginLogCreateSchema) -> LoginLogDetailOutSchema:
        obj = await self.crud.create(data=data)
        if not obj:
            raise CustomException(msg="创建失败")
        return LoginLogDetailOutSchema.model_validate(obj)

    async def delete(self, ids: list[int]) -> None:
        if len(ids) < 1:
            raise CustomException(msg="删除失败，删除对象不能为空")

        existing = await self.crud.get_list(search={"id": ("in", ids)})
        existing_map = {obj.id for obj in existing}
        for nid in ids:
            if nid not in existing_map:
                raise CustomException(msg=f"删除失败，ID为{nid}的数据不存在")

        await self.crud.delete(ids=ids)


class OperationLogService:
    """操作日志管理服务。"""

    def __init__(self, auth: AuthSchema) -> None:
        self.auth = auth
        self.crud = CRUDBase[OperationLogModel, OperationLogCreateSchema, None](model=OperationLogModel, auth=auth)

    async def create(self, data: OperationLogCreateSchema) -> OperationLogDetailOutSchema:
        obj = await self.crud.create(data=data)
        if not obj:
            raise CustomException(msg="创建失败")
        return OperationLogDetailOutSchema.model_validate(obj)

    async def page(
        self,
        page_no: int,
        page_size: int,
        search: OperationLogQueryParam | None = None,
        order_by: list[dict[str, str]] | None = None,
    ) -> PageResultSchema:
        return await self.crud.page(
            offset=(page_no - 1) * page_size,
            limit=page_size,
            order_by=order_by or [{"id": "desc"}],
            search=vars(search) if search else None,
            out_schema=OperationLogOutSchema,
        )

    async def detail(self, id: int) -> OperationLogDetailOutSchema:
        return await self.crud.get_or_404(id=id, out_schema=OperationLogDetailOutSchema)

    async def delete(self, ids: list[int]) -> None:
        if len(ids) < 1:
            raise CustomException(msg="删除失败，删除对象不能为空")
        existing = await self.crud.get_list(search={"id": ("in", ids)})
        existing_map = {obj.id for obj in existing}
        for nid in ids:
            if nid not in existing_map:
                raise CustomException(msg="删除失败，该数据不存在")
        await self.crud.delete(ids=ids)
