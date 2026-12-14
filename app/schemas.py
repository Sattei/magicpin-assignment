from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, Field


Scope = Literal["category", "merchant", "customer", "trigger"]

Role = Literal["merchant", "customer"]

SendAs = Literal["vera", "merchant_on_behalf"]

CTA = Literal[
    "binary_yes_no",
    "open_ended",
    "multi_choice_slot",
    "binary_confirm_cancel",
    "none"
]


class ContextRequest(BaseModel):
    scope: Scope
    context_id: str
    version: int
    payload: dict[str, Any]
    delivered_at: datetime | None = None


class ContextResponse(BaseModel):
    accepted: Literal[True] = True
    ack_id: str
    stored_at: datetime


class TickRequest(BaseModel):
    now: datetime
    available_triggers: list[str] = Field(default_factory=list)


class ComposedMessage(BaseModel):
    conversation_id: str
    merchant_id: str
    customer_id: str | None = None
    send_as: SendAs
    trigger_id: str
    template_name: str
    template_params: list[str]
    body: str = Field(min_length=1)
    cta: CTA
    suppression_key: str
    rationale: str


class TickResponse(BaseModel):
    actions: list[ComposedMessage] = Field(
        default_factory=list,
        max_length=20
    )


class ReplyRequest(BaseModel):
    conversation_id: str
    merchant_id: str | None = None
    customer_id: str | None = None
    from_role: Role
    message: str
    received_at: datetime
    turn_number: int


class SendReply(BaseModel):
    action: Literal["send"] = "send"
    body: str = Field(min_length=1)
    cta: CTA
    rationale: str


class WaitReply(BaseModel):
    action: Literal["wait"] = "wait"
    wait_seconds: int = Field(gt=0)
    rationale: str


class EndReply(BaseModel):
    action: Literal["end"] = "end"
    rationale: str


ReplyResponse = SendReply | WaitReply | EndReply


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    uptime_seconds: int
    contexts_loaded: dict[Scope, int]


class MetadataResponse(BaseModel):
    team_name: str
    team_members: list[str]
    model: str
    approach: str
    contact_email: str
    version: str
    submitted_at: datetime