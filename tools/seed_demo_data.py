"""Bơm dữ liệu mẫu cho dashboard, ghi THẲNG vào Firestore (hoặc thư mục data/ nếu chưa có file khoá).

  python tools/seed_demo_data.py                 # (hoặc: python -m tools.seed_demo_data) 30 ngày phiên/sự kiện + 48 giờ số đo, hỏi xác nhận trước khi ghi
  python -m tools.seed_demo_data --days 14 --yes # bỏ qua câu hỏi xác nhận
  python -m tools.seed_demo_data --clear         # xoá toàn bộ dữ liệu do script này bơm (không đụng dữ liệu thật)

Mọi bản ghi do script tạo đều gắn `seed: true` nên xoá sạch được bằng --clear.
Ghi vào devices/{DEVICE_ID}/{readings,events,sessions} đúng schema backend đang ghi. KHÔNG sửa document trạng thái.

Số lượt ghi mặc định ≈ 2.500 (hạn mức miễn phí 20.000 lượt ghi/ngày). Số đo định kỳ chỉ cần ~48 giờ vì dashboard
chỉ dùng cửa sổ đó, nên không bơm 30 ngày số đo (sẽ tốn hàng chục nghìn lượt ghi vô ích).
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # để chạy được cả `python tools/seed_demo_data.py`

from common import config  # noqa: E402
from common.store import COLLECTIONS, get_store  # noqa: E402

HOUR_W = [1, 1, 1, 1, 2, 4, 9, 9, 5, 3, 3, 4, 6, 4, 3, 3, 3, 4, 6, 8, 8, 6, 3, 2]   # giờ cao điểm: sáng và tối
BLUE, WHITE, BROWN, YELLOW = (172, 208, 234), (236, 237, 238), (118, 86, 54), (205, 195, 100)
GAS_BASE, GAS_THR = 600.0, 1000.0          # ADC: mức nền ~600, ngưỡng = nền + 400 (như firmware)
FSR_SIT = 2600.0                           # ADC khi có người ngồi


def _in(t, windows):
    return any(a <= t <= b for a, b in windows)


def generate(days: int, seed: int, readings_hours: float, step_s: int, keep_live_hours: float, now: datetime):
    rnd = random.Random(seed)
    tz = ZoneInfo(config.TZ)
    end = now - timedelta(hours=keep_live_hours)       # chừa khoảng gần đây cho dữ liệu thật từ ESP32
    sessions, events = [], []
    brown, yellow, white, seated = [], [], [], []

    for d in range(days, -1, -1):
        day0 = (now.astimezone(tz) - timedelta(days=d)).replace(hour=0, minute=0, second=0, microsecond=0)
        for _ in range(rnd.randint(0, 2)):             # lúc mực nước thấp, cảm biến thấy nền sứ trắng
            w0 = (day0 + timedelta(minutes=rnd.randint(0, 1380))).astimezone(timezone.utc)
            white.append((w0, w0 + timedelta(minutes=rnd.randint(30, 90))))
        n_use = max(1, round(rnd.gauss(7 if day0.weekday() >= 5 else 6, 1.8)))
        for _ in range(n_use):
            hour = rnd.choices(range(24), HOUR_W)[0]
            entry = (day0 + timedelta(hours=hour, minutes=rnd.randint(0, 59), seconds=rnd.randint(0, 59))).astimezone(timezone.utc)
            sit = int(min(1500, max(30, rnd.lognormvariate(5.8, 0.5))))        # ~5 phút, đuôi dài
            exit_ = entry + timedelta(seconds=sit)
            if exit_ > end - timedelta(minutes=10):
                continue
            detected = rnd.random() < 0.3
            flushes = rnd.choices([0, 1, 2], [0.07, 0.85, 0.08])[0]
            flush_ts = [exit_ + timedelta(seconds=15 + 25 * i + rnd.randint(0, 15)) for i in range(flushes)]

            sessions.append({"ts": entry, "exit": exit_, "sit_seconds": sit, "detected": detected,
                             "flush_count": flushes, "water_l": round(flushes * config.WATER_PER_FLUSH_L, 1)})
            events += [{"ts": entry, "type": "seat_in"}, {"ts": exit_, "type": "seat_out"}]
            long_s = getattr(config, "LONG_SIT_S", 1200)
            if sit > long_s:
                events.append({"ts": entry + timedelta(seconds=long_s), "type": "long_sit"})
            seated.append((entry, exit_))

            clear_at = (flush_ts[0] + timedelta(seconds=10)) if flush_ts else exit_ + timedelta(minutes=5)
            if detected:                               # có mùi + màu nâu cho tới khi xả
                t = entry + timedelta(seconds=int(sit * rnd.uniform(0.4, 0.9)))
                events.append({"ts": t, "type": "detect", "gas": round(rnd.gauss(1450, 110)),
                               "r": 118.0, "g": 86.0, "b": 54.0})
                brown.append((t - timedelta(seconds=30), max(clear_at, t + timedelta(minutes=2))))
            elif rnd.random() < 0.55:                  # nước tiểu pha vào nước xanh -> vàng
                yellow.append((exit_ - timedelta(seconds=40), clear_at))
            for i, ft in enumerate(flush_ts):
                events.append({"ts": ft, "type": "flush", "source": "web", "cmd_id": f"{rnd.getrandbits(32):08x}"})

    readings = []
    t = max(now - timedelta(hours=readings_hours), now - timedelta(days=days))
    while t < end:
        sit_now, in_brown = _in(t, seated), _in(t, brown)
        if in_brown:
            rgb, gas = BROWN, rnd.gauss(1450, 100)
        elif _in(t, yellow):
            rgb, gas = YELLOW, rnd.gauss(GAS_BASE, 25)
        elif _in(t, white):
            rgb, gas = WHITE, rnd.gauss(GAS_BASE, 25)
        else:
            rgb, gas = BLUE, rnd.gauss(GAS_BASE, 25)
        readings.append({
            "ts": t, "gas": round(gas), "gas_threshold": GAS_THR,
            "r": round(rgb[0] + rnd.gauss(0, 3), 1), "g": round(rgb[1] + rnd.gauss(0, 3), 1), "b": round(rgb[2] + rnd.gauss(0, 3), 1),
            "force": round(rnd.gauss(FSR_SIT, 150)) if sit_now else max(0, round(rnd.gauss(15, 8))),
            "led": "red" if sit_now else "green",
        })
        t += timedelta(seconds=step_s)

    for coll in (sessions, events, readings):
        for doc in coll:
            doc["seed"] = True
    return readings, events, sessions


def clear(store, dev: str) -> int:
    """Xoá mọi bản ghi có seed == true; dữ liệu thật từ ESP32 không có trường này nên được giữ nguyên."""
    total = 0
    for name in COLLECTIONS:
        if store.kind == "firestore":
            from google.cloud.firestore_v1.base_query import FieldFilter
            snaps = list(store._dev(dev).collection(name).where(filter=FieldFilter("seed", "==", True)).stream())
            for i in range(0, len(snaps), 400):
                batch = store.db.batch()
                for s in snaps[i:i + 400]:
                    batch.delete(s.reference)
                batch.commit()
            total += len(snaps)
        else:
            p = store._dir(dev) / f"{name}.jsonl"
            if not p.exists():
                continue
            keep, dropped = [], 0
            for line in p.read_text("utf-8").splitlines():
                if line.strip() and json.loads(line).get("seed"):
                    dropped += 1
                elif line.strip():
                    keep.append(line)
            p.write_text("".join(x + "\n" for x in keep), "utf-8")
            total += dropped
    return total


def _ask(prompt: str) -> bool:
    try:
        return input(prompt).strip().lower() == "y"
    except EOFError:           # không có terminal để trả lời (vd chạy trong script) -> coi như không đồng ý
        return False


def _target(store, dev: str) -> str:
    if store.kind == "firestore":
        return f"Firestore, project '{getattr(store.db, 'project', '?')}', document devices/{dev}"
    return f"thư mục local data/{dev} (CHƯA có file khoá Firebase, không phải Firestore)"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=30, help="số ngày phiên/sự kiện")
    ap.add_argument("--readings-hours", type=float, default=48, help="số giờ số đo định kỳ (dashboard chỉ dùng 48 giờ)")
    ap.add_argument("--readings-step", type=int, default=120, help="giây giữa 2 số đo (firmware thật: 120, demo: 15)")
    ap.add_argument("--keep-live-hours", type=float, default=3, help="chừa N giờ gần đây cho dữ liệu thật, không bơm vào")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--yes", action="store_true", help="không hỏi xác nhận")
    ap.add_argument("--clear", action="store_true", help="chỉ xoá dữ liệu do script này bơm rồi thoát")
    a = ap.parse_args()

    store, dev = get_store(), config.DEVICE_ID
    print(f"Đích: {_target(store, dev)}")

    if a.clear:
        if not a.yes and not _ask("Xoá mọi bản ghi seed trên? [y/N] "):
            sys.exit("Đã huỷ.")
        print(f"Đã xoá {clear(store, dev)} bản ghi seed.")
        return

    readings, events, sessions = generate(a.days, a.seed, a.readings_hours, a.readings_step, a.keep_live_hours,
                                          datetime.now(timezone.utc))
    n = len(readings) + len(events) + len(sessions)
    print(f"Sẽ ghi {n} bản ghi: {len(sessions)} phiên, {len(events)} sự kiện, {len(readings)} số đo "
          f"(≈ {n} lượt ghi, hạn mức miễn phí 20.000/ngày)")
    if not a.yes and not _ask("Tiếp tục ghi? [y/N] "):
        sys.exit("Đã huỷ, chưa ghi gì.")

    store.add_docs(dev, "sessions", sessions)
    store.add_docs(dev, "events", events)
    store.add_docs(dev, "readings", readings)
    print("Xong. Mở dashboard, bấm 'Làm mới dữ liệu' ở sidebar (hoặc chờ ~30 giây).")
    print("Xoá dữ liệu mẫu bất cứ lúc nào:  python -m tools.seed_demo_data --clear")


if __name__ == "__main__":
    main()