from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.schemas import ContextRequest, ContextResponse
from app.services.context_manager import process_context


router = APIRouter(prefix="/v1")


@router.post("/context", response_model=ContextResponse)
async def receive_context(ctx: ContextRequest, request: Request):
    if len(await request.body()) > 500 * 1024:
        return JSONResponse(
            status_code=400,
            content={
                "accepted": False,
                "reason": "payload_too_large"
            }
        )

    result = await run_in_threadpool(process_context, ctx)

    if not result["accepted"]:
        status = 409 if result["reason"] == "stale_version" else 400

        return JSONResponse(
            status_code=status,
            content=result
        )

    return result