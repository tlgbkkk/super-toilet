"""Gui tin nhan Telegram (ID 6). Khong cau hinh token thi chi in log."""
from __future__ import annotations

import logging

import requests

from common import config

log = logging.getLogger("telegram")


def enabled() -> bool:
    return bool(config.TELEGRAM_TOKEN and config.TELEGRAM_CHAT_ID)


def send(text: str) -> bool:
    if not enabled():
        log.info("[Telegram tat] %s", text.replace("\n", " | "))
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{config.TELEGRAM_TOKEN}/sendMessage",
            json={"chat_id": config.TELEGRAM_CHAT_ID, "text": text},
            timeout=10,
        )
        if not r.ok:
            log.warning("Telegram loi %s: %s", r.status_code, r.text[:200])
        return r.ok
    except requests.RequestException as e:
        log.warning("Telegram khong gui duoc: %s", e)
        return False
