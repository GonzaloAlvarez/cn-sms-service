"""Read-only server-rendered UI. Auth lives at traefik (Authentik forward-auth);
this app renders for whoever reaches it. All message content is escaped by
Jinja2 autoescape (SMS bodies are untrusted input).
"""

import math
import time

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app import config, db

router = APIRouter()
templates = Jinja2Templates(directory="templates")


def _phone_status(conn) -> dict:
    device = db.get_device_state(conn)
    if not device:
        return {"known": False, "cls": "unknown", "label": "phone never seen"}
    age = int(time.time()) - device["last_seen_epoch"]
    if age < 1800:
        cls = "ok"
    elif age < 7200:
        cls = "warn"
    else:
        cls = "bad"
    if age < 90:
        human = f"{age}s"
    elif age < 5400:
        human = f"{age // 60}m"
    else:
        human = f"{age // 3600}h"
    return {
        "known": True,
        "cls": cls,
        "label": f"phone seen {human} ago",
        "device_id": device["device_id"],
    }


@router.get("/", response_class=HTMLResponse)
async def index() -> RedirectResponse:
    return RedirectResponse(url="/messages", status_code=302)


@router.get("/messages", response_class=HTMLResponse)
def messages(request: Request, q: str = "", sender: str = "", date_from: str = "",
             date_to: str = "", page: int = 1):
    conn = db.connect()
    try:
        try:
            rows, total = db.query_messages(conn, q, sender, date_from, date_to, page)
        except ValueError:  # bad date input
            rows, total = db.query_messages(conn, q, sender, page=page)
            date_from = date_to = ""
        status = _phone_status(conn)
    finally:
        conn.close()
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "rows": rows,
            "total": total,
            "page": max(page, 1),
            "pages": max(math.ceil(total / config.PAGE_SIZE), 1),
            "q": q,
            "sender": sender,
            "date_from": date_from,
            "date_to": date_to,
            "status": status,
        },
    )


@router.get("/messages/{event_id}", response_class=HTMLResponse)
def message_detail(request: Request, event_id: str):
    conn = db.connect()
    try:
        row = db.get_message(conn, event_id)
        status = _phone_status(conn)
    finally:
        conn.close()
    if row is None:
        return HTMLResponse("not found", status_code=404)
    return templates.TemplateResponse(
        request,
        "detail.html",
        {"m": row, "raw_pretty": db.pretty_raw_json(row["raw_event_json"]), "status": status},
    )
