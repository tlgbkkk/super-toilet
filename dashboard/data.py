"""Đọc dữ liệu từ Firestore theo kiểu TĂNG DẦN để tiết kiệm lượt đọc (free: 50.000 lượt đọc/ngày).

Lần đầu: lấy cả cửa sổ gần nhất của mỗi collection. Các lần sau (mỗi `ttl` giây): chỉ hỏi các bản ghi có
ts >= (ts mới nhất đã có - overlap), rồi khử trùng theo `_id`. Một bản duy nhất dùng chung cho mọi người xem.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pandas as pd

SPEC = {
    # window: giữ bao lâu trong bộ nhớ | limit: tối đa số bản ghi lần đầu | overlap: lùi lại để không sót bản ghi ghi trễ
    "readings": dict(window=timedelta(hours=48), limit=9000, overlap=timedelta(seconds=45)),
    "events": dict(window=timedelta(days=35), limit=6000, overlap=timedelta(minutes=3)),
    "sessions": dict(window=timedelta(days=35), limit=3000, overlap=timedelta(minutes=15)),
}
WINDOW_DAYS = {k: v["window"].total_seconds() / 86400 for k, v in SPEC.items()}


class DataHub:
    def __init__(self, store, device_id: str, ttl: int = 30):
        self.store, self.dev, self.ttl = store, device_id, ttl
        self._lock = threading.RLock()
        self._frames: dict[str, pd.DataFrame] = {}
        self._fetched: dict[str, datetime] = {}
        self.reads = 0            # số bản ghi đã đọc từ store (để theo dõi lượt đọc)

    def get(self, name: str) -> pd.DataFrame:
        """DataFrame (ts UTC) của collection `name`; tự làm mới nếu quá `ttl` giây."""
        spec = SPEC[name]
        with self._lock:
            now = datetime.now(timezone.utc)
            last = self._fetched.get(name)
            if last is None or (now - last).total_seconds() >= self.ttl:
                self._refresh(name, now, spec)
            return self._frames[name]

    def _refresh(self, name: str, now: datetime, spec: dict) -> None:
        frame = self._frames.get(name)
        floor = now - spec["window"]
        if frame is None or frame.empty:
            new = self.store.query(self.dev, name, floor, limit=spec["limit"])
            merged = new
        else:
            since = max(frame["ts"].max().to_pydatetime() - spec["overlap"], floor)
            new = self.store.query(self.dev, name, since)
            merged = pd.concat([frame, new], ignore_index=True)
            if "_id" in merged.columns:
                merged = merged.drop_duplicates("_id", keep="last")
        self.reads += len(new)
        if not merged.empty:
            merged = merged[merged["ts"] >= pd.Timestamp(floor)].sort_values("ts", kind="stable").tail(spec["limit"])
        self._frames[name] = merged.reset_index(drop=True)
        self._fetched[name] = now

    def invalidate(self) -> None:
        """Buộc lần get() kế tiếp hỏi lại store (dùng sau khi chính dashboard ghi dữ liệu, chế độ mock)."""
        with self._lock:
            self._fetched.clear()

    def fetched_at(self) -> datetime | None:
        with self._lock:
            return min(self._fetched.values()) if len(self._fetched) == len(SPEC) else None 