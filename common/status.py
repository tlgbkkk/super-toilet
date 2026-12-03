"""Hàm dùng chung cho backend và dashboard: parse thời gian, trạng thái thiết bị, luật cho phép xả."""
from __future__ import annotations

from datetime import datetime, timezone

from . import config


def parse_dt(v):
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def is_online(status: dict, now: datetime) -> bool:
    seen = parse_dt(status.get("last_seen"))
    return bool(seen and (now - seen).total_seconds() <= config.OFFLINE_AFTER_S)


def is_flushing(status: dict, now: datetime) -> bool:
    """flushing=True nhưng quá hạn ack thì coi như đã kết thúc (tránh kẹt trạng thái)."""
    if not status.get("flushing"):
        return False
    started = parse_dt(status.get("flush_started_at"))
    return not (started and (now - started).total_seconds() > config.FLUSH_ACK_TIMEOUT_S + 5)


def flush_block_reason(status: dict, now: datetime):
    """Trả về (code, message) nếu KHÔNG được xả, ngược lại None. Backend là nơi quyết định cuối cùng."""
    if not is_online(status, now):
        return "offline", "Thiết bị đang offline"
    if is_flushing(status, now):
        return "busy", "Đang xả nước, vui lòng đợi"
    if status.get("occupied") and not config.ALLOW_FLUSH_WHEN_OCCUPIED:
        return "occupied", "Đang có người sử dụng"
    last = parse_dt(status.get("last_flush_at"))
    if last and (now - last).total_seconds() < config.FLUSH_COOLDOWN_S:
        return "cooldown", "Vừa xả xong, vui lòng đợi vài giây"
    return None


def device_view(status: dict, now: datetime) -> dict:
    last_detect = status.get("last_detect") or None
    detect_recent = False
    if last_detect:
        t = parse_dt(last_detect.get("ts"))
        detect_recent = bool(t and (now - t).total_seconds() <= config.DETECT_BANNER_S)
    return {
        "online": is_online(status, now),
        "occupied": bool(status.get("occupied")),
        "flushing": is_flushing(status, now),
        "last_seen": parse_dt(status.get("last_seen")),
        "latest": status.get("latest") or {},
        "last_detect": last_detect,
        "detect_recent": detect_recent,
        "flush_block": flush_block_reason(status, now),
    }
