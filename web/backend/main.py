from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse

from backend.api.mission import mission_router
from backend.api.routes import read_router, write_router
from backend.config import load_settings
from backend.errors import validation_error_handler
from backend.status_relay import StatusRelay
from backend.store import RouteStore

# Largest request body, in bytes (status 413 above it). A 500-waypoint route is about 25 KB. 
# HTTP only: WebSocket messages aren't counted.
MAX_BODY_BYTES = 64 * 1024


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    # Settings are read at startup. Requires an operator token defined in .env
    settings = load_settings()
    app.state.settings = settings
    # Fed by the ROS link
    app.state.relay = StatusRelay()
    # Blocks briefly, but before any request is served. StoreError stops startup.
    store = RouteStore(settings.db_path)
    store.init()
    app.state.store = store
    yield


app = FastAPI(
    title="LSEV App Backend",
    lifespan=lifespan,
    max_body_size=MAX_BODY_BYTES,
    exception_handlers={RequestValidationError: validation_error_handler},
)
app.include_router(read_router)
app.include_router(write_router)
app.include_router(mission_router)


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return "<!DOCTYPE html><html><head><title>LSEV</title></head><body><h1>Hello, World!</h1></body></html>"

@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}
