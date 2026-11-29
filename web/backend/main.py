from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from backend.config import load_settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    # Settings are read at startup. Requires an operator token defined in .env
    app.state.settings = load_settings()
    yield


app = FastAPI(title="LSEV App Backend", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return "<!DOCTYPE html><html><head><title>LSEV</title></head><body><h1>Hello, World!</h1></body></html>"

@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}