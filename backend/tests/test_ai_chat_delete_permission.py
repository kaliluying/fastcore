from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.plugin.module_ai.chat.controller import delete_session_controller


def test_chat_delete_requires_session_delete_permission() -> None:
    controller = Path("app/plugin/module_ai/chat/controller.py").read_text(encoding="utf-8")
    delete_section = controller.split("async def delete_session_controller", 1)[1].split(
        "@ChatRouter.post",
        1,
    )[0]

    assert 'Depends(AuthPermission(["module_ai:session:delete"]))' in delete_section
    assert "Depends(get_current_user)" not in delete_section
    assert "module_ai:chat:delete" not in delete_section


async def test_chat_delete_does_not_report_success_when_flush_fails():
    result = Mock()
    result.scalars.return_value.all.return_value = [SimpleNamespace(is_deleted=False)]
    db = SimpleNamespace(
        execute=AsyncMock(return_value=result), flush=AsyncMock(side_effect=SQLAlchemyError("write failed"))
    )
    auth = SimpleNamespace(db=db, user=SimpleNamespace(id=1))
    with pytest.raises(SQLAlchemyError, match="write failed"):
        await delete_session_controller(["fixture-session"], auth)
