from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse

from app.config import settings
from app.database import init_db
from app.routes.context import router as context_router
from time import monotonic
from datetime import datetime, timezone
from app.routes.system import router as system_router
from app.routes.tick import router as tick_router
from app.routes.reply import router as reply_router
@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()

    app.state.started_at = monotonic()
    app.state.started_at_utc = datetime.now(timezone.utc)

    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    lifespan=lifespan
)


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    if request.url.path == "/v1/context":
        reason = "invalid_request"

        if any("scope" in e["loc"] for e in exc.errors()):
            reason = "invalid_scope"

        return JSONResponse(
            status_code=400,
            content={
                "accepted": False,
                "reason": reason,
                "details": "Invalid context request"
            }
        )

    return await request_validation_exception_handler(request, exc)


app.include_router(context_router)
app.include_router(system_router)
app.include_router(tick_router)
app.include_router(reply_router)