import asyncio
import logging
from time import monotonic
from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool
from app.database import get_blocked_recipients, get_suppressed_keys, save_conversations
from app.schemas import TickRequest, TickResponse
from app.services.decision_engine import select_candidates
from app.services.message_composer import compose_message, prepare_fallback

router = APIRouter(prefix="/v1")
logger = logging.getLogger(__name__)

@router.post("/tick", response_model=TickResponse)
async def tick(req: TickRequest):
    deadline = monotonic() + 10
    suppressed = await run_in_threadpool(get_suppressed_keys)
    blocked = await run_in_threadpool(get_blocked_recipients, req.now)
    candidates = await run_in_threadpool(select_candidates, req, suppressed, blocked)
    if not candidates:
        return TickResponse()
    semaphore = asyncio.Semaphore(4)
    async def compose(candidate):
        async with semaphore:
            try:
                return await compose_message(candidate, req.now, deadline)
            except Exception:
                logger.exception("Composition failed")
                return None
    tasks = [asyncio.create_task(compose(c)) for c in candidates]
    done, pending = await asyncio.wait(tasks, timeout=max(0, deadline-monotonic()))
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    actions = []
    for candidate, task in zip(candidates, tasks):
        result = task.result() if task in done else None
        if result is None:
            try:
                result = prepare_fallback(candidate, req.now)
            except Exception:
                logger.exception("Fallback failed")
        if result is not None:
            actions.append(result)
    saved = await run_in_threadpool(save_conversations, actions, req.now)
    return TickResponse(actions=saved)
