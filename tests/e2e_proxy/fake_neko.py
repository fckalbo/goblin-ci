"""Minimal Neko-shaped HTTP/WS for e2e proxy tests."""

from __future__ import annotations

from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket


def build_fake_neko() -> Starlette:
    async def login(request):
        session_id = request.path_params["session_id"]
        return JSONResponse(
            {"token": "fake", "profile": {"is_admin": False}},
            headers={
                "set-cookie": f"NEKO_SESSION=fake; Path=/; HttpOnly"
            },
        )

    async def home(_request):
        return HTMLResponse("<html><body><h1>neko fake</h1></body></html>")

    async def ws_endpoint(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_text('{"event":"init"}')
        await websocket.close()

    return Starlette(
        routes=[
            Route("/s/{session_id}/api/login", login, methods=["POST"]),
            Route("/s/{session_id}/", home),
            Route("/s/{session_id}", home),
            WebSocketRoute("/s/{session_id}/ws", ws_endpoint),
            WebSocketRoute("/s/{session_id}/api/ws", ws_endpoint),
        ]
    )