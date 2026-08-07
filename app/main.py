"""App factory + host-enforcement middleware + healthz/metrics.

Run: python -m app.main  (uvicorn, single worker — SQLite WAL likes one writer
process; the browser reads happily alongside).
"""

import logging

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles

from app import config, db, metrics, ui, webhook

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

WEBHOOK_PATHS = {"/v1/webhooks/smsgate"}
OPEN_PATHS = {"/healthz", "/metrics"}


def create_app() -> FastAPI:
    db.init()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def enforce_host(request: Request, call_next):
        # Defense-in-depth behind traefik's path-scoped routers: the UI must
        # not answer on the unauthenticated webhook hostname and vice versa.
        host = (request.headers.get("host") or "").split(":")[0].lower()
        path = request.url.path
        if path in OPEN_PATHS or path.startswith("/static/"):
            return await call_next(request)
        if path in WEBHOOK_PATHS:
            if config.WEBHOOK_HOST and host != config.WEBHOOK_HOST.lower():
                return Response(status_code=404)
        else:
            if config.UI_HOST and host != config.UI_HOST.lower():
                return Response(status_code=404)
        return await call_next(request)

    @app.get("/healthz")
    def healthz() -> Response:
        try:
            conn = db.connect()
            try:
                conn.execute("SELECT 1 FROM messages LIMIT 1")
            finally:
                conn.close()
        except Exception:
            return Response(content="db unavailable", status_code=503)
        return Response(content="ok", media_type="text/plain")

    @app.get("/metrics")
    def prometheus_metrics() -> Response:
        return Response(content=metrics.render(), media_type="text/plain; version=0.0.4")

    app.include_router(webhook.router)
    app.include_router(ui.router)
    app.mount("/static", StaticFiles(directory="static"), name="static")
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=config.BIND_HOST,
        port=config.BIND_PORT,
        workers=1,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
    )
