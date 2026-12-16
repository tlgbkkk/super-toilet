"""Xử lý dữ liệu bằng Pandas cho dashboard."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from common import config

PERIODS = {"Ngày": "h", "Tuần": "D", "Tháng": "D"}
PERIOD_LABEL = {"Ngày": "trong ngày", "Tuần": "trong tuần", "Tháng": "trong tháng"}
# Biểu đồ khí/màu dựa trên số đo định kỳ (dày) nên chỉ lấy cửa sổ gần nhất, không theo cả tuần/tháng
SENSOR_HOURS = {"Ngày": 24, "Tuần": 48, "Tháng": 48}

EVENT_LABEL = {
    "detect": "Phát hiện", "flush": "Xả nước", "flush_failed": "Xả nước thất bại",
    "seat_in": "Có người ngồi", "seat_out": "Rời đi", "long_sit": "Ngồi quá lâu",
}


def local_now() -> datetime:
    return datetime.now(ZoneInfo(config.TZ))


def period_range(period: str, now: datetime):
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    days = {"Ngày": 0, "Tuần": 6, "Tháng": 29}[period]
    return midnight - timedelta(days=days), PERIODS[period]


def sensor_since(period: str, now: datetime) -> datetime:
    return now - timedelta(hours=SENSOR_HOURS[period])


def localize(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in ("ts", "exit"):
        if c in df.columns:
            df[c] = df[c].dt.tz_convert(config.TZ)
    return df


def from_time(df: pd.DataFrame, t) -> pd.DataFrame:
    """Các dòng có ts >= t (an toàn với DataFrame rỗng)."""
    if df.empty or "ts" not in df.columns:
        return df
    return df[df["ts"] >= pd.Timestamp(t)]


def bucket_index(since, now, freq):
    return pd.date_range(pd.Timestamp(since).floor(freq), pd.Timestamp(now).floor(freq), freq=freq)


def count_by_bucket(df: pd.DataFrame, idx, freq) -> pd.Series:
    if df.empty:
        return pd.Series(0, index=idx)
    return df.groupby(df["ts"].dt.floor(freq)).size().reindex(idx, fill_value=0)


def mean_by_bucket(df: pd.DataFrame, col: str, idx, freq) -> pd.Series:
    if df.empty or col not in df.columns:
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


SESSION_COLS = ["Giờ vào", "Giờ ra", "Thời gian ngồi", "Phát hiện"]


def sessions_table(sessions: pd.DataFrame, limit: int | None = None, open_since=None, now=None,
                   only_detected: bool = False) -> pd.DataFrame:
    """Bảng lịch sử phiên (mới nhất trên cùng). Có `open_since` thì thêm dòng "đang ngồi" ở đầu."""
    rows = []
    if open_since is not None and now is not None and not only_detected:
        rows.append({
            "Giờ vào": pd.Timestamp(open_since).tz_convert(config.TZ).strftime("%d/%m %H:%M"),
            "Giờ ra": "đang ngồi",
            "Thời gian ngồi": fmt_mmss((pd.Timestamp(now) - pd.Timestamp(open_since)).total_seconds()),
            "Phát hiện": "-",
        })
    if not sessions.empty:
        s = sessions.sort_values("ts", ascending=False)
        if only_detected and "detected" in s:
            s = s[s["detected"].fillna(False).astype(bool)]
        if limit:
            s = s.head(max(0, limit - len(rows)))
        for _, r in s.iterrows():
            rows.append({
                "Giờ vào": r["ts"].strftime("%d/%m %H:%M"),
                "Giờ ra": r["exit"].strftime("%H:%M") if "exit" in r and pd.notna(r["exit"]) else "-",
                "Thời gian ngồi": fmt_mmss(r.get("sit_seconds")),
                "Phát hiện": "Có" if bool(r.get("detected")) else "Không",
            })
    return pd.DataFrame(rows, columns=SESSION_COLS)


def recent_events_text(events: pd.DataFrame, n: int = 8) -> str:
    if events.empty or "type" not in events.columns:
        return "Chưa có sự kiện"
    last = events.sort_values("ts", ascending=False).head(n)
    return "  ·  ".join(f"{r.ts:%H:%M} {EVENT_LABEL.get(r.type, r.type)}" for r in last.itertuples())