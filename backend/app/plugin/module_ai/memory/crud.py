"""基于项目数据库的记忆增删改查。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select

from app.core.base_schema import AuthSchema
from app.core.logger import logger

from .model import AiMemoryModel
from .schema import MemoryCreateSchema, MemoryUpdateSchema


@dataclass(slots=True)
class MemoryEntry:
    """记忆条目的普通数据对象。"""

    id: int
    user_id: str
    team_id: str | None = None
    memory_type: str = "fact"
    category: str | None = None
    key: str = ""
    value: str = ""
    priority: int = 0
    is_active: bool = True
    created_time: Any = None
    updated_time: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "team_id": self.team_id,
            "memory_type": self.memory_type,
            "category": self.category,
            "key": self.key,
            "value": self.value,
            "priority": self.priority,
            "is_active": self.is_active,
            "created_time": self.created_time,
            "updated_time": self.updated_time,
        }


class MemoryCRUD:
    """记忆数据层，为 AI 助手提供按用户隔离的通用长期记忆。"""

    def __init__(self, auth: AuthSchema) -> None:
        self.auth = auth
        self.db = auth.db
        self.user_id = str(auth.user.id) if auth and auth.user and auth.user.id is not None else "anonymous"
        self.team_id = None

    async def get_by_id(self, memory_id: int) -> MemoryEntry | None:
        obj = await self._get_model(memory_id)
        return self._to_entry(obj) if obj else None

    async def list_crud(
        self,
        search: dict[str, Any] | None = None,
    ) -> list[MemoryEntry]:
        try:
            stmt = select(AiMemoryModel).where(
                AiMemoryModel.user_id == self.user_id,
                AiMemoryModel.is_deleted.is_(False),
            )
            if search:
                if "memory_type" in search and search["memory_type"]:
                    stmt = stmt.where(AiMemoryModel.memory_type == search["memory_type"])
                if "category" in search and search["category"]:
                    stmt = stmt.where(AiMemoryModel.category == search["category"])
                if "key" in search and search["key"]:
                    stmt = stmt.where(AiMemoryModel.key.like(f"%{search['key']}%"))
                if "is_active" in search and search["is_active"] is not None:
                    stmt = stmt.where(AiMemoryModel.is_active == search["is_active"])
            stmt = stmt.order_by(AiMemoryModel.priority.desc(), AiMemoryModel.updated_time.desc())
            result = await self.db.execute(stmt)
            return [self._to_entry(obj) for obj in result.scalars().all()]
        except Exception as e:
            logger.error("获取记忆列表失败: {}", e)
            return []

    async def page_crud(
        self,
        *,
        offset: int,
        limit: int,
        search: dict[str, Any] | None = None,
    ) -> tuple[list[MemoryEntry], int]:
        """从数据库获取一页记忆及匹配记录总数。

        Args:
            offset: 跳过的匹配记录数。
            limit: 最多返回的记录数。
            search: 可选的记忆筛选条件。

        Returns:
            由当前页条目和匹配记录总数组成的元组。
        """
        try:
            filters = [
                AiMemoryModel.user_id == self.user_id,
                AiMemoryModel.is_deleted.is_(False),
            ]
            search = search or {}
            if search.get("memory_type"):
                filters.append(AiMemoryModel.memory_type == search["memory_type"])
            if search.get("category"):
                filters.append(AiMemoryModel.category == search["category"])
            if search.get("key"):
                filters.append(AiMemoryModel.key.like(f"%{search['key']}%"))
            if search.get("is_active") is not None:
                filters.append(AiMemoryModel.is_active == search["is_active"])

            from sqlalchemy import func

            total_result = await self.db.execute(select(func.count(AiMemoryModel.id)).where(*filters))
            total = int(total_result.scalar() or 0)
            result = await self.db.execute(
                select(AiMemoryModel)
                .where(*filters)
                .order_by(AiMemoryModel.priority.desc(), AiMemoryModel.updated_time.desc())
                .offset(offset)
                .limit(limit)
            )
            return [self._to_entry(obj) for obj in result.scalars().all()], total
        except Exception as e:
            logger.error("获取记忆分页失败: {}", e)
            return [], 0

    async def count_active_memories(self) -> int:
        count = await self.db.scalar(
            select(func.count(AiMemoryModel.id)).where(
                AiMemoryModel.user_id == self.user_id,
                AiMemoryModel.is_deleted.is_(False),
            )
        )
        return int(count or 0)

    async def find_by_key(self, key: str, *, for_update: bool = False) -> MemoryEntry | None:
        stmt = select(AiMemoryModel).where(
            AiMemoryModel.user_id == self.user_id,
            AiMemoryModel.key == key.strip(),
            AiMemoryModel.is_deleted.is_(False),
        )
        if for_update:
            stmt = stmt.with_for_update()
        obj = (await self.db.execute(stmt)).scalars().first()
        return self._to_entry(obj) if obj else None

    async def create_crud(self, data: MemoryCreateSchema) -> MemoryEntry | None:
        try:
            key = data.key.strip()
            value = data.value.strip()
            obj = AiMemoryModel(
                user_id=self.user_id,
                team_id=self.team_id,
                memory_type=data.memory_type,
                category=data.category.strip() or None if data.category is not None else None,
                key=key,
                value=value,
                priority=data.priority,
                is_active=data.is_active,
            )
            self.db.add(obj)
            await self.db.flush()
            await self.db.refresh(obj)
            return self._to_entry(obj)
        except Exception as e:
            logger.exception("创建记忆失败: {}", e)
            return None

    async def update_crud(
        self,
        memory_id: int,
        data: MemoryUpdateSchema,
        *,
        expected_not_modified_after: datetime | None = None,
        skip_inactive: bool = False,
        for_update: bool = False,
    ) -> bool:
        try:
            obj = await self._get_model(memory_id, for_update=for_update)
            if not obj:
                return False
            if skip_inactive and not obj.is_active:
                return False
            if expected_not_modified_after is not None and obj.updated_time and obj.updated_time > expected_not_modified_after:
                return False
            update_data = data.model_dump(exclude_unset=True)
            if "priority" in update_data and update_data["priority"] is None:
                update_data.pop("priority")
            if "is_active" in update_data and update_data["is_active"] is None:
                update_data.pop("is_active")
            if "memory_type" in update_data and update_data["memory_type"] is None:
                update_data.pop("memory_type")
            for field_name, field_value in update_data.items():
                if hasattr(obj, field_name):
                    setattr(obj, field_name, field_value)
            await self.db.flush()
            return True
        except Exception as e:
            logger.error("更新记忆失败: {}", e)
            return False

    async def delete_crud(self, memory_ids: list[int]) -> int:
        if not memory_ids:
            return 0
        result = await self.db.execute(
            select(AiMemoryModel).where(
                AiMemoryModel.id.in_(memory_ids),
                AiMemoryModel.user_id == self.user_id,
                AiMemoryModel.is_deleted.is_(False),
            )
        )
        matched = list(result.scalars().all())
        for obj in matched:
            obj.is_deleted = True
        await self.db.flush()
        return len(matched)

    async def get_active_memories(self, *, memory_type: str | None = None, limit: int = 50) -> list[MemoryEntry]:
        """获取用于注入提示词的活跃记忆（按优先级、更新时间、ID 确定性降序）。"""
        stmt = select(AiMemoryModel).where(
            AiMemoryModel.user_id == self.user_id,
            AiMemoryModel.is_active.is_(True),
            AiMemoryModel.is_deleted.is_(False),
        )
        if memory_type:
            stmt = stmt.where(AiMemoryModel.memory_type == memory_type)
        stmt = (
            stmt.order_by(
                AiMemoryModel.priority.desc(),
                AiMemoryModel.updated_time.desc(),
                AiMemoryModel.id.desc(),
            )
            .limit(max(1, limit))
        )
        result = await self.db.execute(stmt)
        return [self._to_entry(obj) for obj in result.scalars().all()]

    async def upsert(
        self,
        memory_type: str,
        key: str,
        value: str,
        *,
        category: str | None = None,
        priority: int | None = None,
        expected_not_modified_after: datetime | None = None,
        max_memories: int | None = None,
    ) -> tuple[MemoryEntry | None, str]:
        """按 user_id + key 安全创建或更新记忆条目（行锁防重、尊重停用/人工修改/软删除）。

        Returns:
            (entry, status) 其中 status 为 created / updated / inactive_conflict /
            modified_conflict / deleted_conflict / limit_reached。
        """
        normalized_key = key.strip()
        normalized_value = value.strip()
        stmt = (
            select(AiMemoryModel)
            .where(
                AiMemoryModel.user_id == self.user_id,
                AiMemoryModel.key == normalized_key,
                AiMemoryModel.is_deleted.is_(False),
            )
            .order_by(AiMemoryModel.id.desc())
            .with_for_update()
        )
        result = await self.db.execute(stmt)
        existing = result.scalars().first()

        if existing:
            if not existing.is_active:
                return None, "inactive_conflict"
            if (
                expected_not_modified_after is not None
                and existing.updated_time is not None
                and existing.updated_time > expected_not_modified_after
            ):
                return None, "modified_conflict"
            existing.memory_type = memory_type
            existing.value = normalized_value
            if category is not None:
                existing.category = category
            if priority is not None:
                existing.priority = priority
            await self.db.flush()
            await self.db.refresh(existing)
            logger.info("更新已有记忆: key={}, user={}", normalized_key, self.user_id)
            return self._to_entry(existing), "updated"

        if expected_not_modified_after is not None:
            recently_deleted = await self.db.scalar(
                select(AiMemoryModel.id)
                .where(
                    AiMemoryModel.user_id == self.user_id,
                    AiMemoryModel.key == normalized_key,
                    AiMemoryModel.is_deleted.is_(True),
                    AiMemoryModel.updated_time > expected_not_modified_after,
                )
                .limit(1)
            )
            if recently_deleted is not None:
                return None, "deleted_conflict"

        if max_memories is not None and await self.count_active_memories() >= max_memories:
            return None, "limit_reached"

        obj = AiMemoryModel(
            user_id=self.user_id,
            team_id=self.team_id,
            memory_type=memory_type,
            category=category,
            key=normalized_key,
            value=normalized_value,
            priority=priority if priority is not None else 0,
            is_active=True,
        )
        self.db.add(obj)
        await self.db.flush()
        await self.db.refresh(obj)
        logger.info("创建新记忆: key={}, user={}", normalized_key, self.user_id)
        return self._to_entry(obj), "created"

    async def _get_model(self, memory_id: int, *, for_update: bool = False) -> AiMemoryModel | None:
        stmt = select(AiMemoryModel).where(
            AiMemoryModel.id == memory_id,
            AiMemoryModel.user_id == self.user_id,
            AiMemoryModel.is_deleted.is_(False),
        )
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.db.execute(stmt)
        return result.scalars().first()

    @staticmethod
    def _to_entry(obj: AiMemoryModel) -> MemoryEntry:
        return MemoryEntry(
            id=obj.id,
            user_id=obj.user_id,
            team_id=obj.team_id,
            memory_type=obj.memory_type,
            category=getattr(obj, "category", None),
            key=obj.key,
            value=obj.value,
            priority=getattr(obj, "priority", 0),
            is_active=getattr(obj, "is_active", True),
            created_time=obj.created_time,
            updated_time=obj.updated_time,
        )
