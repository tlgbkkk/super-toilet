"""Xử lý dữ liệu bằng Pandas cho dashboard (ID 5/7)."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from common import config

PERIODS = {"Ngày": "h", "Tuần": "D", "Tháng": "D"}
PERIOD_LABEL = {"Ngày": "trong ngày", "Tuần": "trong tuần", "Tháng": "trong tháng"}
SENSOR_MAX_DAYS = 7  # giới hạn truy vấn số đo 2 phút/lần để không đọc quá nhiều document

EVENT_LABEL = {
    "detect": "Phát hiện", "flush": "Xả nước", "flush_failed": "Xả nước thất bại",
    "seat_in": "Đang có người", "seat_out": "Rời đi", "long_sit": "Ngồi quá lâu",
}


def local_now() -> datetime:
    return datetime.now(ZoneInfo(config.TZ))


def period_range(period: str, now: datetime):
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    days = {"Ngày": 0, "Tuần": 6, "Tháng": 29}[period]
    return midnight - timedelta(days=days), PERIODS[period]


def sensor_since(since: datetime, now: datetime) -> datetime:
    floor = (now - timedelta(days=SENSOR_MAX_DAYS)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(since, floor)


def localize(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in ("ts", "exit"):
        if c in df.columns:
            df[c] = df[c].dt.tz_convert(config.TZ)
    return df


def bucket_index(since, now, freq):
    return pd.date_range(pd.Timestamp(since).floor(freq), pd.Timestamp(now).floor(freq), freq=freq)


def count_by_bucket(df: pd.DataFrame, idx, freq) -> pd.Series:
    if df.empty:
        return pd.Series(0, index=idx)
    return df.groupby(df["ts"].dt.floor(freq)).size().reindex(idx, fill_value=0)


def mean_by_bucket(df: pd.DataFrame, col: str, idx, freq) -> pd.Series:
    if df.empty:
        return pd.Series(float("nan"), index=idx)
    return df.groupby(df["ts"].dt.floor(freq))[col].mean().reindex(idx)


def events_of(events: pd.DataFrame, type_: str) -> pd.DataFrame:
    if events.empty or "type" not in events.columns:
        return events.iloc[0:0]
    return events[events["type"] == type_]


def fmt_mmss(seconds) -> str:
    if seconds is None or pd.isna(seconds):
        return "--:--"
    s = int(round(seconds))
    return f"{s // 60:02d}:{s % 60:02d}"


def kpis(sessions: pd.DataFrame, events: pd.DataFrame) -> dict:
    flushes = len(events_of(events, "flush"))
    return {
        "usage": len(sessions),
        "water_l": flushes * config.WATER_PER_FLUSH_L,
        "avg_sit_s": sessions["sit_seconds"].mean() if "sit_seconds" in sessions and len(sessions) else None,
    }


def sessions_table(sessions: pd.DataFrame, limit: int | None = None) -> pd.DataFrame:
    cols = ["Giờ vào", "Giờ ra", "Thời gian ngồi", "Phát hiện", "Số lần xả", "Nước ước tính"]
    if sessions.empty:
        return pd.DataFrame(columns=cols)
    s = sessions.sort_values("ts", ascending=False)
    if limit:
        s = s.head(limit)
    return pd.DataFrame({
        "Giờ vào": s["ts"].dt.strftime("%d/%m %H:%M"),
        "Giờ ra": s["exit"].dt.strftime("%H:%M"),
        "Thời gian ngồi": s["sit_seconds"].map(fmt_mmss),
        "Phát hiện": s["detected"].map({True: "Có", False: "Không"}),
        "Số lần xả": s["flush_count"].astype(int),
        "Nước ước tính": s["water_l"].map(lambda v: f"{v:g} lít"),
    }).reset_index(drop=True)


def recent_events_text(events: pd.DataFrame, n: int = 8) -> str:
    if events.empty:
        return "Chưa có sự kiện"
    last = events.sort_values("ts", ascending=False).head(n)
    return "  ·  ".join(f"{r.ts:%H:%M} {EVENT_LABEL.get(r.type, r.type)}" for r in last.itertuples())
