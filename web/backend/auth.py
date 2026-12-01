"""Operator token check for the write endpoints.

Attach it at router level:

    router = APIRouter(dependencies=[Depends(require_operator_token)])

The token is a shared password sent as `Authorization: Bearer ...`. It is compared in
constant time and never logged or echoed in a response.

Check order: the endpoint never runs without the token, but some checks happen before 
this one. An oversized body gets 413 and malformed JSON gets 422 before the 401.
 A well-formed body with invalid fields gets the 401.
"""

import secrets
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.config import ENV_OPERATOR_TOKEN, Settings

MISSING_TOKEN_DETAIL = "operator token required in the Authorization header (Bearer scheme)"
WRONG_TOKEN_DETAIL = "operator token is wrong"
NOT_CONFIGURED_DETAIL = "server not configured"

# auto_error=False so we raise our own 401 with our own reasons. HTTPBearer still adds the
# scheme to the OpenAPI schema (the Authorize button on /docs).
_bearer = HTTPBearer(auto_error=False, description=f"Operator token ({ENV_OPERATOR_TOKEN})")


def get_settings(request: Request) -> Settings:
    """Settings loaded by the lifespan. 503 if it never ran."""
    settings = getattr(request.app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NOT_CONFIGURED_DETAIL)
    return settings


SettingsDep = Annotated[Settings, Depends(get_settings)]


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, detail, headers={"WWW-Authenticate": "Bearer"}
    )


async def require_operator_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    settings: SettingsDep,
) -> None:
    """401 unless the request carries `Authorization: Bearer` with the operator token."""
    if credentials is None:  # no header, empty, not Bearer, or Bearer with nothing after it
        raise _unauthorized(MISSING_TOKEN_DETAIL)
    # Compare bytes: compare_digest raises TypeError on a str with non-ASCII characters,
    # which would turn a wrong token into a 500.
    sent = credentials.credentials.encode()
    if not secrets.compare_digest(sent, settings.operator_token.encode()):
        raise _unauthorized(WRONG_TOKEN_DETAIL)


OperatorTokenDep = Annotated[None, Depends(require_operator_token)]
