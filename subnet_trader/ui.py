from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

STATIC_ROOT = Path(__file__).resolve().parent / "static"
ASSETS_ROOT = STATIC_ROOT / "assets"
INDEX_FILE = STATIC_ROOT / "index.html"


def register_ui(app: FastAPI) -> None:
    app.mount("/ui/assets", StaticFiles(directory=ASSETS_ROOT), name="ui-assets")

    @app.get("/ui", include_in_schema=False)
    @app.get("/ui/", include_in_schema=False)
    @app.get("/ui/fills", include_in_schema=False)
    @app.get("/ui/decisions", include_in_schema=False)
    async def dashboard() -> FileResponse:
        return FileResponse(INDEX_FILE)
