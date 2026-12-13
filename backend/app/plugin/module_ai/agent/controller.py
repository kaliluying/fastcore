from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.common.response import SuccessResponse
from app.core.base_schema import AuthSchema
from app.core.dependencies import AuthPermission
from app.core.router_class import OperationLogRoute

from .runtime import decide_approval
from .schema import AgentApprovalDecisionSchema, AgentRunCreateSchema
from .service import cancel_run, create_run, get_run, list_runs
from .tools import permitted_tools

AgentRouter = APIRouter(route_class=OperationLogRoute, prefix="/agent", tags=["AI诊断任务"])
AgentAuth = Annotated[AuthSchema, Depends(AuthPermission(["module_ai:chat:ws"]))]


@AgentRouter.post("/runs", summary="创建诊断任务", openapi_extra={"x-audit-payload": False})
async def create_agent_run(data: AgentRunCreateSchema, auth: AgentAuth):
    return SuccessResponse(data=await create_run(auth, data))


@AgentRouter.get("/runs", summary="本人诊断任务列表")
async def list_agent_runs(auth: AgentAuth, limit: Annotated[int, Query(ge=1, le=50)] = 20):
    return SuccessResponse(data=await list_runs(auth, limit))


@AgentRouter.get("/runs/{run_id}", summary="读取诊断进度和结果")
async def get_agent_run(run_id: str, auth: AgentAuth, after_seq: Annotated[int, Query(ge=0)] = 0):
    return SuccessResponse(data=await get_run(auth, run_id, after_seq=after_seq))


@AgentRouter.get("/capabilities", summary="当前账号可用的 AI 工具")
async def agent_capabilities(auth: AgentAuth):
    return SuccessResponse(
        data={"write_tools": sorted(name for name, spec in permitted_tools(auth).items() if spec.write)}
    )


@AgentRouter.post("/runs/{run_id}/approvals/{approval_id}", summary="批准或拒绝写操作")
async def decide_agent_approval(run_id: str, approval_id: str, data: AgentApprovalDecisionSchema, auth: AgentAuth):
    if data.decision == "approve" and auth.db.get_bind().dialect.name in {"mysql", "postgresql"}:
        # 前置依赖只读；审批必须在等待业务行锁后看到已提交的撤权。
        await auth.db.rollback()
        await auth.db.connection(execution_options={"isolation_level": "READ COMMITTED"})
    return SuccessResponse(data=await decide_approval(auth, run_id, approval_id, data.decision))


@AgentRouter.post("/runs/{run_id}/cancel", summary="取消本人诊断任务", openapi_extra={"x-audit-payload": False})
async def cancel_agent_run(run_id: str, auth: AgentAuth):
    return SuccessResponse(data=await cancel_run(auth, run_id))
