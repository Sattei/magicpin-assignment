from datetime import datetime, timezone
from time import monotonic

from fastapi import APIRouter, Request

from app.config import settings
from app.database import count_contexts
from app.schemas import HealthResponse, MetadataResponse
from app.database import clear_all_state

router = APIRouter(prefix="/v1")


@router.get("/healthz", response_model=HealthResponse)
def health(request: Request):
    return {
        "status": "ok",
        "uptime_seconds": int(
            monotonic() - request.app.state.started_at
        ),
        "contexts_loaded": count_contexts()
    }


@router.get("/metadata", response_model=MetadataResponse)
def metadata(request: Request):
    return {
        "team_name": settings.team_name,
        "team_members": settings.team_members,
        "model": settings.llm_model,
        "approach": settings.approach,
        "contact_email": settings.contact_email,
        "version": settings.app_version,
        "submitted_at": (
            settings.submitted_at
            or request.app.state.started_at_utc
        )
    }
@router.post("/teardown")
def teardown():
    clear_all_state()
    return {"status": "ok"}