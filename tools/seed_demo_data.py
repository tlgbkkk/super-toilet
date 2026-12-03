from __future__ import annotations

import argparse
import random
from datetime import datetime, timedelta, timezone

from common import config
from common.store import get_store

HOUR_W = [1, 1, 1, 1, 2, 4, 9, 9, 5, 3, 3, 4, 6, 4, 3, 3, 3, 4, 6, 8, 8, 6, 3, 2]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    random.seed(a.seed)
    store, dev = get_store(), config.DEVICE_ID
    now = datetime.now(timezone.utc)
    sessions, events, busy, tints = [], [], [], []

    for d in range(a.days, -1, -1):
        day0 = (now - timedelta(days=d)).replace(hour=0, minute=0, second=0, microsecond=0)
        # múi giờ VN = UTC+7 -> lệch để giờ cao điểm rơi đúng giờ địa phương
        day0 -= timedelta(hours=7)
        for _ in range(max(1, round(random.gauss(6, 1.5)))):
            hour = random.choices(range(24), HOUR_W)[0]
            entry = day0 + timedelta(hours=hour, minutes=random.randint(0, 59), seconds=random.randint(0, 59))
            if entry > now - timedelta(minutes=5):
                continue
            sit = int(random.lognormvariate(5.7, 0.55))  # ~300s
            exit_ = entry + timedelta(seconds=sit)
            detected = random.random() < 0.3
            flushes = random.choices([0, 1, 2], [0.07, 0.85, 0.08])[0]
            sessions.append({"ts": entry, "exit": exit_, "sit_seconds": sit, "detected": detected,
                             "flush_count": flushes, "water_l": round(flushes * config.WATER_PER_FLUSH_L, 1)})
            events += [{"ts": entry, "type": "seat_in"}, {"ts": exit_, "type": "seat_out"}]
            if detected:
                t = entry + timedelta(seconds=int(sit * random.uniform(0.4, 0.9)))
                events.append({"ts": t, "type": "detect", "gas": random.randint(450, 700),
                               "r": random.randint(90, 140), "g": random.randint(70, 100), "b": random.randint(40, 70)})
                busy.append((t - timedelta(seconds=30), t + timedelta(minutes=3)))
            if not detected and random.random() < 0.6:   # nước vàng nhạt vài phút sau khi dùng
                tints.append((exit_ - timedelta(seconds=40), exit_ + timedelta(minutes=random.randint(2, 4))))
            for i in range(flushes):
                events.append({"ts": exit_ + timedelta(seconds=15 + 20 * i), "type": "flush",
                               "source": "web", "cmd_id": f"seed{random.randint(1000, 9999)}"})

    readings, t = [], now - timedelta(days=min(a.days, 7))
    while t < now:
        hot = any(s <= t <= e for s, e in busy)
        gas = random.gauss(560 if hot else 260, 25)
        yellow = any(s <= t <= e for s, e in tints)
        if hot:
            rgb = (random.gauss(115, 8), random.gauss(85, 6), random.gauss(55, 5))
        elif yellow:
            rgb = (random.gauss(212, 6), random.gauss(190, 6), random.gauss(95, 8))
        else:
            rgb = (random.gauss(205, 6), random.gauss(210, 6), random.gauss(212, 6))
        readings.append({"ts": t, "gas": round(gas), "gas_threshold": config.GAS_THRESHOLD,
                         "r": round(rgb[0]), "g": round(rgb[1]), "b": round(rgb[2]),
                         "force": 0, "led": "green"})
        t += timedelta(minutes=2)

    store.add_docs(dev, "sessions", sessions)
    store.add_docs(dev, "events", events)
    store.add_docs(dev, "readings", readings)
    print(f"[{store.kind}] sessions={len(sessions)} events={len(events)} readings={len(readings)}")


if __name__ == "__main__":
    main()