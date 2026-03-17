from __future__ import annotations

import logging

from .config import Settings


def build_app():
    from .api import create_app
    from .service import TradingService

    settings = Settings.from_env()
    service = TradingService(settings)
    return create_app(service)


def run() -> None:
    try:
        import uvicorn
    except ModuleNotFoundError as exc:
        raise SystemExit("Install project dependencies with `pip install -e .`") from exc

    settings = Settings.from_env()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))
    app = build_app()
    uvicorn.run(app, host=settings.host, port=settings.port)
