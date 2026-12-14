from app.schemas import ContextRequest
from app.database import save_context


IDENTITY_FIELDS = {
    "category": "slug",
    "merchant": "merchant_id",
    "customer": "customer_id",
    "trigger": "id"
}


def process_context(ctx: ContextRequest):
    field = IDENTITY_FIELDS[ctx.scope]

    if ctx.payload.get(field) != ctx.context_id:
        return {
            "accepted": False,
            "reason": "invalid_payload",
            "details": f"{field} must match context_id"
        }

    return save_context(ctx)