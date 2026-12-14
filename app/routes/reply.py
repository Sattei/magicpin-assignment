from fastapi import APIRouter

from app.schemas import ReplyRequest, ReplyResponse
from app.services.conversation_engine import respond


router = APIRouter(prefix="/v1")


@router.post("/reply", response_model=ReplyResponse)
async def reply(req: ReplyRequest):
    return await respond(req)