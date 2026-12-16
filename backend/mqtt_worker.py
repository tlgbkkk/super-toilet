"""Cau noi MQTT <-> Store.

ESP32 --MQTT--> Bridge --> Firestore/Local (devices/{id}, readings, events, sessions) + Telegram
Dashboard --POST /api/flush--> Bridge --MQTT--> ESP32 (servo)

Topic :
  vao : sensor/telemetry  sensor/poop  sensor/occupancy  sensor/session
        event/flush       status/heartbeat  status/device
  ra  : cmd/flush
"""
from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import paho.mqtt.client as mqtt

from backend import telegram
from common import config
from common.status import flush_block_reason, iso
from common.store import get_store

log = logging.getLogger("bridge")


def topic(suffix: str) -> str:
    return f"{config.MQTT_BASE}/{suffix}"


class FlushError(Exception):
    def __init__(self, code: str, message: str, http: int = 409):
        super().__init__(message)
        self.code, self.message, self.http = code, message, http


def _dt(epoch, default: datetime) -> datetime:
    """Epoch tu ESP32 -> datetime UTC; epoch = 0 (chua dong bo NTP) thi dung `default`."""
    try:
        e = float(epoch)
    except (TypeError, ValueError):
        return default
    return datetime.fromtimestamp(e, timezone.utc) if e > 1.7e9 else default


def _num(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


class Bridge:
    def __init__(self):
        self.store = get_store()
        self.dev = config.DEVICE_ID
        self.lock = threading.RLock()
        self._stop = threading.Event()

        # Trang thai trong bo nho (tranh doc Firestore lien tuc)
        self.occupied = False
        self.occupied_since: datetime | None = None
        self.long_sit_sent = False
        self.cur_flushes = 0            # so lan xa trong luc dang co nguoi
        self.cur_detected = False
        self.pending_cmds: dict[str, datetime] = {}
        self.pending_sessions: list[dict] = []   # phien da ket thuc, cho gan not so lan xa
        self.last_notified: dict[str, datetime] = {}

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=f"toilet-backend-{uuid.uuid4().hex[:6]}")
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message

    # ------------------------------------------------------------ vong doi
    def start(self):
        self.client.connect_async(config.MQTT_HOST, config.MQTT_PORT, keepalive=60)
        self.client.loop_start()
        threading.Thread(target=self._watchdog, daemon=True, name="watchdog").start()
        log.info("Bridge chay: broker=%s:%s base=%s store=%s",
                 config.MQTT_HOST, config.MQTT_PORT, config.MQTT_BASE, self.store.kind)

    def stop(self):
        self._stop.set()
        self._finalize_sessions(force=True)
        self.client.loop_stop()
        self.client.disconnect()

    # ------------------------------------------------------------ MQTT
    def _on_connect(self, client, userdata, flags, reason_code, properties):
        log.info("MQTT ket noi: %s", reason_code)
        client.subscribe([(topic("sensor/#"), 1), (topic("event/#"), 1), (topic("status/#"), 1)])

    def _on_message(self, client, userdata, msg):
        suffix = msg.topic[len(config.MQTT_BASE) + 1:]
        try:
            p = json.loads(msg.payload.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            log.warning("JSON loi o %s: %r", msg.topic, msg.payload[:80])
            return
        handler = {
            "sensor/telemetry": self._telemetry,
            "sensor/poop": self._detect,
            "sensor/occupancy": self._occupancy,
            "sensor/session": self._session,
            "event/flush": self._flush_ack,
            "status/heartbeat": self._heartbeat,
            "status/device": self._device_status,
        }.get(suffix)
        if handler is None:
            return
        try:
            handler(p)
        except Exception:
            log.exception("Loi xu ly %s", suffix)

    # ------------------------------------------------------------ handler: cam bien
    def _telemetry(self, p: dict):
        now = datetime.now(timezone.utc)
        doc = {
            "ts": _dt(p.get("ts"), now),
            "gas": _num(p.get("gas")),
            "gas_threshold": _num(p.get("gas_thr"), config.GAS_THRESHOLD),
            "r": _num(p.get("r")), "g": _num(p.get("g")), "b": _num(p.get("b")),
            "force": _num(p.get("force")), "led": p.get("led"),
        }
        self.store.add_docs(self.dev, "readings", [doc])

    def _heartbeat(self, p: dict):
        now = datetime.now(timezone.utc)
        latest = {k: p[k] for k in ("gas", "r", "g", "b", "force", "led") if k in p}
        fields = {"last_seen": iso(now), "occupied": bool(p.get("occupied")), "latest": latest}
        with self.lock:
            self.occupied = bool(p.get("occupied"))
            if self.occupied and self.occupied_since is None:    # dong bo lai sau khi backend khoi dong lai
                self.occupied_since = now - timedelta(seconds=int(p.get("sit_s", 0) or 0))
                fields["occupied_since"] = iso(self.occupied_since)
            if not self.occupied:
                self.occupied_since = None
        self.store.update_status(self.dev, **fields)

    def _device_status(self, p: dict):
        now = datetime.now(timezone.utc)
        if p.get("online"):
            self.store.update_status(self.dev, last_seen=iso(now))
        else:   # LWT: thiet bi mat ket noi -> hien Offline ngay
            stale = now - timedelta(seconds=config.OFFLINE_AFTER_S + 1)
            self.store.update_status(self.dev, last_seen=iso(stale))

    def _detect(self, p: dict):
        now = datetime.now(timezone.utc)
        ts = _dt(p.get("ts"), now)
        info = {"gas": _num(p.get("gas"), 0.0), "r": _num(p.get("r"), 0.0),
                "g": _num(p.get("g"), 0.0), "b": _num(p.get("b"), 0.0)}
        self.store.add_docs(self.dev, "events", [{"ts": ts, "type": "detect", **info}])
        self.store.update_status(self.dev, last_detect={"ts": iso(ts), **info})
        with self.lock:
            if self.occupied:
                self.cur_detected = True
        local = ts.astimezone(ZoneInfo(config.TZ))
        self._notify("detect",
                     f"🚽 Phát hiện lúc {local:%H:%M}\nMức khí: {info['gas']:.0f}\n"
                     f"Màu: R{info['r']:.0f} G{info['g']:.0f} B{info['b']:.0f} 💩")

    def _occupancy(self, p: dict):
        now = datetime.now(timezone.utc)
        ts = _dt(p.get("ts"), now)
        occ = bool(p.get("occupied"))
        with self.lock:
            self.occupied = occ
            if occ:
                self.occupied_since = ts
                self.long_sit_sent = False
                self.cur_flushes = 0
                self.cur_detected = False
            else:
                self.occupied_since = None
        self.store.add_docs(self.dev, "events", [{"ts": ts, "type": "seat_in" if occ else "seat_out"}])
        fields = {"occupied": occ}
        if occ:
            fields.update(occupied_since=iso(ts))
        self.store.update_status(self.dev, **fields)

    def _session(self, p: dict):
        now = datetime.now(timezone.utc)
        sit = int(_num(p.get("sit_s"), 0) or 0)
        ts_out = _dt(p.get("ts_out"), now)
        ts_in = _dt(p.get("ts_in"), ts_out - timedelta(seconds=sit))
        with self.lock:
            flushes, detected = self.cur_flushes, bool(p.get("detected")) or self.cur_detected
            self.cur_flushes, self.cur_detected = 0, False
            self.occupied, self.occupied_since = False, None
            doc = {"ts": ts_in, "exit": ts_out, "sit_seconds": sit,
                   "detected": detected, "flush_count": flushes}
            # Giu lai de nhung lan xa NGAY SAU khi roi di van tinh vao phien nay
            self.pending_sessions.append({"doc": doc, "due": now + timedelta(seconds=config.SESSION_HOLD_S)})

    # ------------------------------------------------------------ xa nuoc (ID 2)
    def request_flush(self, source: str = "web") -> str:
        now = datetime.now(timezone.utc)
        with self.lock:
            status = self.store.get_status(self.dev)
            block = flush_block_reason(status, now)      # backend la noi quyet dinh cuoi cung
            if block:
                raise FlushError(*block)
            if not self.client.is_connected():
                raise FlushError("mqtt_down", "Backend mất kết nối MQTT", 503)
            cmd_id = uuid.uuid4().hex[:8]
            self.client.publish(topic("cmd/flush"), json.dumps({"cmd_id": cmd_id, "source": source}), qos=1)
            self.pending_cmds[cmd_id] = now
            self.store.update_status(self.dev, flushing=True, flush_started_at=iso(now))
        log.info("Gui lenh xa %s", cmd_id)
        return cmd_id

    def _flush_ack(self, p: dict):
        now = datetime.now(timezone.utc)
        state, cmd_id = p.get("state"), p.get("cmd_id") or ""
        if state == "flushing":
            with self.lock:
                src = "web" if cmd_id in self.pending_cmds else "device"
                self.pending_cmds.pop(cmd_id, None)
                if self.occupied:
                    self.cur_flushes += 1
                elif self.pending_sessions:
                    self.pending_sessions[-1]["doc"]["flush_count"] += 1
            self.store.add_docs(self.dev, "events",
                                [{"ts": now, "type": "flush", "source": src, "cmd_id": cmd_id}])
            self.store.update_status(self.dev, flushing=True, flush_started_at=iso(now),
                                     last_flush_at=iso(now))
        elif state == "ready":
            self.store.update_status(self.dev, flushing=False)

    # ------------------------------------------------------------ Telegram (ID 6)
    def _notify(self, kind: str, text: str):
        now = datetime.now(timezone.utc)
        with self.lock:
            last = self.last_notified.get(kind)
            if last and (now - last).total_seconds() < config.TELEGRAM_COOLDOWN_S:
                return
            self.last_notified[kind] = now

        def work():
            if telegram.send(text):
                # ghi lai len cloud: da gui thong bao loai nao, luc nao
                self.store.update_status(self.dev, last_notified={kind: iso(now)})
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ tac vu nen
    def _finalize_sessions(self, force: bool = False):
        now = datetime.now(timezone.utc)
        with self.lock:
            ready = [s for s in self.pending_sessions if force or s["due"] <= now]
            self.pending_sessions = [s for s in self.pending_sessions if s not in ready]
        for s in ready:
            d = s["doc"]
            d["water_l"] = round(d["flush_count"] * config.WATER_PER_FLUSH_L, 1)
            self.store.add_docs(self.dev, "sessions", [d])
            log.info("Ghi phien: ngoi %ss, xa %s lan", d["sit_seconds"], d["flush_count"])

    def _watchdog(self):
        while not self._stop.wait(1.0):
            now = datetime.now(timezone.utc)
            try:
                # 1) lenh xa qua han khong co ack -> that bai
                with self.lock:
                    late = [c for c, t in self.pending_cmds.items()
                            if (now - t).total_seconds() > config.FLUSH_ACK_TIMEOUT_S]
                    for c in late:
                        del self.pending_cmds[c]
                for c in late:
                    self.store.add_docs(self.dev, "events",
                                        [{"ts": now, "type": "flush_failed", "cmd_id": c}])
                    self.store.update_status(self.dev, flushing=False)
                    log.warning("Lenh xa %s khong co phan hoi", c)

                # 2) ngoi qua lau
                with self.lock:
                    since = self.occupied_since
                    long_sit = (self.occupied and since is not None and not self.long_sit_sent
                                and (now - since).total_seconds() >= config.LONG_SIT_S)
                    if long_sit:
                        self.long_sit_sent = True
                if long_sit:
                    mins = int((now - since).total_seconds() // 60)
                    self.store.add_docs(self.dev, "events", [{"ts": now, "type": "long_sit"}])
                    self._notify("long_sit", f"⏰ Có người ngồi quá lâu: khoảng {mins} phút")

                # 3) ghi cac phien da het han giu
                self._finalize_sessions()
            except Exception:
                log.exception("watchdog loi")
