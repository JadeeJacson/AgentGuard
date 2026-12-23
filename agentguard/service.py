"""Optional local HTTP boundary. No public-network or production auth claim."""
from dataclasses import asdict
from hmac import compare_digest
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, Depends
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr, StrictInt

from . import __version__
from .contracts import Principal, Intent, GuardError
from .gateway import Gateway


class DTO(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class AdmitDTO(DTO):
    grant_id: StrictStr


class IntentDTO(DTO):
    session_id: StrictStr
    run_id: StrictStr
    tool_call_id: StrictStr
    client_request_id: StrictStr
    tool: StrictStr
    args: dict[str, Any]


class ReviewDTO(DTO):
    plan_digest: StrictStr
    approve: StrictBool


class PermitDTO(DTO):
    resource: StrictStr
    max_uses: StrictInt
    ttl_seconds: StrictInt


class BatchItem(ReviewDTO):
    request_id: StrictStr


class BatchDTO(DTO):
    items: list[BatchItem]


def create_app(gateway: Gateway, tokens: dict[str, Principal]) -> FastAPI:
    if (not tokens or any(len(k) < 24 or not k.isascii() for k in tokens)
        or len({p.id for p in tokens.values()}) != len(tokens)):
        raise ValueError("unique local bearer identities; tokens must be 24+ ASCII characters")
    credentials = tuple(tokens.items())
    app = FastAPI(title="AgentGuard reference", version=__version__, docs_url=None, redoc_url=None)

    @app.exception_handler(GuardError)
    async def guard_error(request, exc):
        return JSONResponse(status_code=404 if exc.code == "NOT_FOUND" else 409,
                            content={"error": exc.code})

    @app.exception_handler(RequestValidationError)
    async def invalid_dto(request, exc):
        return JSONResponse(status_code=422,content={"error":"INVALID_DTO"})

    def authenticate(authorization: Annotated[str | None, Header()] = None):
        if authorization and authorization.startswith("Bearer "):
            candidate = authorization[7:]
            if candidate.isascii():
                for token, principal in credentials:
                    if compare_digest(candidate, token):
                        return principal
        raise HTTPException(401, detail="unauthorized")

    Actor = Annotated[Principal, Depends(authenticate)]

    @app.post("/v1/sessions/admit")
    def admit(body: AdmitDTO, actor: Actor):
        return {"session_id": gateway.admit(actor, body.grant_id)}

    @app.post("/v1/requests")
    def submit(body: IntentDTO, actor: Actor):
        return asdict(gateway.submit(actor, Intent(**body.model_dump())))

    @app.get("/v1/requests/{rid}")
    def get(rid: str, actor: Actor):
        return asdict(gateway.get(actor, rid))

    @app.post("/v1/requests/{rid}/execute")
    def execute(rid: str, actor: Actor):
        return asdict(gateway.execute(actor, rid))

    @app.get("/v1/requests/{rid}/preview")
    def preview(rid: str, actor: Actor):
        out = gateway.preview(actor, rid)
        return {**out, "receipt": asdict(out["receipt"])}

    @app.post("/v1/requests/{rid}/review")
    def review(rid: str, body: ReviewDTO, actor: Actor):
        return asdict(gateway.review(actor, rid, body.plan_digest, body.approve))

    @app.post("/v1/sessions/{sid}/read-permits")
    def issue_permit(sid: str, body: PermitDTO, actor: Actor):
        return gateway.issue_read_permit(actor,sid,body.resource,body.max_uses,body.ttl_seconds)

    @app.post("/v1/read-permits/{pid}/revoke")
    def revoke_permit(pid: str, actor: Actor):
        gateway.revoke_permit(actor,pid)
        return {"revoked":True}

    @app.post("/v1/reviews/batch")
    def review_batch(body: BatchDTO, actor: Actor):
        return gateway.review_batch(actor,[item.model_dump() for item in body.items])

    @app.post("/v1/sessions/{sid}/close")
    def close_session(sid: str, actor: Actor):
        gateway.close_session(actor,sid)
        return {"closed":True}

    @app.post("/v1/requests/{rid}/cancel")
    def cancel(rid: str, actor: Actor):
        return asdict(gateway.cancel(actor, rid))

    @app.get("/v1/sessions/{sid}/events")
    def events(sid: str, actor: Actor):
        return gateway.events(actor, sid)

    return app
