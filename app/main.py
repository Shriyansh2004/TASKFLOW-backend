from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from socketio import ASGIApp

from app.api.router import api_router
from app.core.config import settings
from app.services.socket_manager import sio

fastapi_app = FastAPI(title=settings.app_name)
fastapi_app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
fastapi_app.include_router(api_router, prefix=settings.api_prefix)


@fastapi_app.get("/health")
async def healthcheck() -> dict[str, str]:
    return {"status": "ok"}


app = ASGIApp(
    socketio_server=sio,
    other_asgi_app=fastapi_app,
    socketio_path=settings.socket_path.lstrip("/"),
)
