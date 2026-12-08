from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from backend.mqtt_worker import Bridge, FlushError
from common import config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

bridge = Bridge()

@asynccontextmanager
async def lifespan(app: FastAPI):
    bridge.start()
    yield
    bridge.stop()


app = FastAPI(title="Super Toilet backend", lifespan=lifespan)


@app.get("/api/health")
def health():
    return {"ok": True, "mqtt": bridge.client.is_connected(), "store": bridge.store.kind,
            "device": config.DEVICE_ID, "topic_base": config.MQTT_BASE}


@app.post("/api/flush")
def flush(x_api_key: str | None = Header(default=None)):
    if config.API_KEY and x_api_key != config.API_KEY:
        raise HTTPException(401, detail={"code": "unauthorized", "message": "Sai API key"})
    try:
        cmd_id = bridge.request_flush("web")
    except FlushError as e:
        raise HTTPException(e.http, detail={"code": e.code, "message": e.message})
    return {"ok": True, "cmd_id": cmd_id}
