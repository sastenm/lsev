"""App-wide exception handlers.

validation_error_handler replaces FastAPI's default 422 handler. The default echoes each rejected
value back in an "input" key, and a NaN or Infinity value can't be written as JSON, so the request
ended in a 500. This handler keeps only type, loc and msg: always JSON-safe, still a reason for
each error, and it never echoes what the client sent.
"""

from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

# A whitelist, not "drop input": ctx and any key a later FastAPI adds could hold the value too.
_KEPT_KEYS = ("type", "loc", "msg")


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422 with {"detail": [{"type", "loc", "msg"}, ...]}, one entry per error."""
    errors = [{key: error[key] for key in _KEPT_KEYS if key in error} for error in exc.errors()]
    return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, content={"detail": errors})
