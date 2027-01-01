"""记忆服务，为 MemoryCRUD 提供增删改查入口。"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_schema import AuthSchema
from app.core.exceptions import CustomException
from app.core.logger import logger

from .crud import MemoryCRUD
from .extractor import ExtractionModel, MemoryExtractor, contains_sensitive_memory_data
from .schema import MemoryCreateSchema, MemoryExtractAction, MemoryOutSchema, MemoryQueryParam, MemoryUpdateSchema

DEFAULT_MAX_MEMORIES_PER_USER = 200


class MemoryService:
    """AI 记忆管理的业务逻辑。"""

    def __init__(self, auth: AuthSchema) -> None:
        self.auth = auth
        self.last_apply_stats: dict[str, int] = {
            "saved": 0,
            "deleted": 0,
            "conflicts": 0,
            "limit_skipped": 0,
            "sensitive_skipped": 0,
        }

    @classmethod
    def for_user(cls, db: AsyncSession, user_id: int | str) -> MemoryService:
        """使用已获授权的用户身份执行内部记忆操作。"""
        normalized_id = int(user_id) if isinstance(user_id, str) and user_id.isdigit() else user_id
        return cls(AuthSchema(user=SimpleNamespace(id=normalized_id), db=db, check_data_scope=False))

    async def page(
        self,
        page_no: int,
        page_size: int,
        search: MemoryQueryParam | None = None,
        order_by: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        crud = MemoryCRUD(self.auth)
        search_dict = search.model_dump(exclude_none=True) if search else {}
        page_items, total = await crud.page_crud(
            offset=(page_no - 1) * page_size,
            limit=page_size,
            search=search_dict,
        )
        return {
            "items": [MemoryOutSchema.model_validate(item.to_dict()) for item in page_items],
            "total": total,
            "page_no": page_no,
            "page_size": page_size,
        }

    async def create(
        self,
        data: MemoryCreateSchema,
        *,
        max_memories: int = DEFAULT_MAX_MEMORIES_PER_USER,
    ) -> dict[str, Any]:
        crud = MemoryCRUD(self.auth)
        existing = await crud.find_by_key(data.key, for_update=True)
        if existing is not None:
            raise CustomException(msg="已存在相同标签的记忆，请直接编辑原记录", status_code=409)
        if await crud.count_active_memories() >= max_memories:
            raise CustomException(
                msg=f"记忆数量已达上限（{max_memories} 条），请先清理旧记忆",
                status_code=400,
            )
        entry = await crud.create_crud(data)
        if not entry:
            raise CustomException(msg="创建记忆失败")
        return MemoryOutSchema.model_validate(entry.to_dict()).model_dump()

    async def update(self, memory_id: int, data: MemoryUpdateSchema) -> bool:
        crud = MemoryCRUD(self.auth)
        if data.key is not None:
            duplicate = await crud.find_by_key(data.key, for_update=True)
            if duplicate is not None and duplicate.id != memory_id:
                raise CustomException(msg="已存在相同标签的记忆，请换用其他标签", status_code=409)
        ok = await crud.update_crud(memory_id, data, for_update=True)
        if not ok:
            raise CustomException(msg="更新记忆失败或记录不存在")
        return True

    async def delete(self, memory_ids: list[int]) -> bool:
        crud = MemoryCRUD(self.auth)
        deleted_count = await crud.delete_crud(memory_ids)
        if deleted_count <= 0:
            raise CustomException(msg="删除记忆失败或记录不存在", status_code=404)
        return True

    async def get_active_memories(self, *, memory_type: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """由 rag.py 调用，获取用于注入提示词的记忆。"""
        crud = MemoryCRUD(self.auth)
        entries = await crud.get_active_memories(memory_type=memory_type, limit=limit)
        return [entry.to_dict() for entry in entries]

    async def extract_from_conversation(
        self,
        *,
        user_message: str,
        assistant_response: str,
        chat_model: ExtractionModel,
        max_memories: int = DEFAULT_MAX_MEMORIES_PER_USER,
    ) -> int:
        """在调用方事务中提取并保存当前用户的记忆。"""
        try:
            actions = await MemoryExtractor(chat_model=chat_model).extract_actions(
                user_message=user_message,
                assistant_response=assistant_response,
                existing_memories=await self.get_active_memories(limit=max_memories),
            )
            return await self.apply_extracted_actions(actions, max_memories=max_memories)
        except Exception as e:
            logger.warning("记忆提取失败（非致命）: error_type={}", type(e).__name__)
            return 0

    async def apply_extracted_actions(
        self,
        actions: list[MemoryExtractAction],
        *,
        job_created_at: datetime | None = None,
        max_memories: int = DEFAULT_MAX_MEMORIES_PER_USER,
    ) -> int:
        """在调用方事务内写入当前用户的记忆，不自行提交。"""
        crud = MemoryCRUD(self.auth)
        stats = {"saved": 0, "deleted": 0, "conflicts": 0, "limit_skipped": 0, "sensitive_skipped": 0}
        for action in actions:
            stats["saved"] += await self._execute_action(
                crud,
                action,
                job_created_at=job_created_at,
                max_memories=max_memories,
                stats=stats,
            )
        self.last_apply_stats = stats
        return stats["saved"]

    async def _execute_action(
        self,
        crud: MemoryCRUD,
        action: MemoryExtractAction,
        *,
        job_created_at: datetime | None = None,
        max_memories: int = DEFAULT_MAX_MEMORIES_PER_USER,
        stats: dict[str, int] | None = None,
    ) -> int:
        if action.action == "delete":
            if action.memory_id is not None:
                deleted = await crud.delete_crud([action.memory_id])
                if deleted > 0:
                    if stats is not None:
                        stats["deleted"] += deleted
                    logger.info("记忆提取: 删除记忆 id={}, count={}, reason={}", action.memory_id, deleted, action.reason)
                    return deleted
            return 0
        if action.action in ("create", "update"):
            key = (action.key or "").strip()
            value = (action.value or "").strip()
            if not key or not value:
                logger.warning("记忆提取: 跳过空 key/value, action={}", action)
                return 0
            if contains_sensitive_memory_data(f"{key}\n{value}"):
                if stats is not None:
                    stats["sensitive_skipped"] += 1
                logger.warning("记忆提取: 跳过包含敏感信息的候选记忆")
                return 0
            if action.action == "update":
                if action.memory_id is None:
                    return 0
                payload: dict[str, Any] = {
                    "memory_type": action.memory_type or "fact",
                    "key": key,
                    "value": value,
                }
                if action.priority is not None:
                    payload["priority"] = action.priority
                if action.category is not None:
                    payload["category"] = action.category
                data = MemoryUpdateSchema.model_validate(payload)
                updated = await crud.update_crud(
                    action.memory_id,
                    data,
                    expected_not_modified_after=job_created_at,
                    skip_inactive=True,
                    for_update=True,
                )
                if not updated and stats is not None:
                    stats["conflicts"] += 1
                    logger.info("记忆提取: 更新存在人工修改/停用/删除冲突，已跳过 id={}", action.memory_id)
                return int(updated)
            entry, status = await crud.upsert(
                memory_type=action.memory_type or "fact",
                key=key,
                value=value,
                category=action.category,
                priority=action.priority,
                expected_not_modified_after=job_created_at,
                max_memories=max_memories,
            )
            if entry is not None:
                return 1
            if stats is not None:
                if status == "limit_reached":
                    stats["limit_skipped"] += 1
                    logger.warning("记忆提取: 已达单用户记忆上限 {}，跳过新增", max_memories)
                else:
                    stats["conflicts"] += 1
                    logger.info("记忆提取: 写入冲突已跳过 status={}", status)
            return 0
        logger.warning("记忆提取: 未知操作类型 action={}", action.action)
        return 0
