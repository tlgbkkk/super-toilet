"""Biểu đồ Plotly cho dashboard.

Nguyên tắc: mọi mốc thời gian được đổi sang giờ địa phương KHÔNG kèm múi giờ trước khi vẽ (tránh Plotly lệch giờ),
số liệu thưa (dữ liệu thật) vẫn đọc được: có nhãn số trên cột, trục nguyên, vùng "không có dữ liệu" không bị nối đường.
"""
from __future__ import annotations

import colorsys

import numpy as np
import pandas as pd
import plotly.graph_objects as go

H = 280
C_GAS, C_THR, C_DETECT = "#2F7FD3", "#E24B4A", "#8D5A2B"
C_USE, C_SIT, C_FLUSH, C_WATER = "#7B8794", "#7F77DD", "#2AA6D6", "#1D9E75"
BAND = "rgba(128,128,128,0.16)"
BAND_LEGEND = "rgba(128,128,128,0.40)"


# ---------------------------------------------------------------- tiện ích
def _nv(x):
    """Bỏ múi giờ nhưng giữ nguyên giờ địa phương (Series / DatetimeIndex / Timestamp)."""
    if isinstance(x, pd.Series):
        return x.dt.tz_localize(None)
    if isinstance(x, pd.DatetimeIndex):
        return x.tz_localize(None)
    return pd.Timestamp(x).tz_localize(None)


def _mmss(sec) -> str:
    s = int(round(sec))
    return f"{s // 60}:{s % 60:02d}"


def _fmt_dur(sec: float) -> str:
    m = round(sec / 60)
    if m < 1:
        return f"{int(round(sec))} giây"
    return f"{m} phút" if m < 60 else (f"{m // 60} giờ {m % 60:02d} phút" if m % 60 else f"{m // 60} giờ")


def _layout(fig, h=H, legend=True):
    fig.update_layout(
        height=h, margin=dict(l=8, r=8, t=34 if legend else 10, b=8),
        hovermode="x unified", bargap=0.25,
        legend=dict(orientation="h", y=1.0, yanchor="bottom", x=0) if legend else dict(visible=False),
        showlegend=legend,
    )
    return fig


def empty(msg="Chưa có dữ liệu", h=H):
    fig = go.Figure()
    fig.add_annotation(text=msg, showarrow=False, font=dict(size=14, color="#888"))
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    fig.update_layout(height=h, margin=dict(l=8, r=8, t=10, b=8))
    return fig


def _break_gaps(ts: pd.Series, y: pd.Series, factor: float = 6, min_gap_s: float = 300):
    """Chèn None ở các khoảng trống lớn để đường không nối qua lúc thiết bị không gửi dữ liệu."""
    ts = ts.reset_index(drop=True)
    y = y.reset_index(drop=True)
    if len(ts) < 3:
        return list(ts), list(y)
    step = float(ts.diff().dt.total_seconds().median())
    limit = max(min_gap_s, factor * step)
    xs, ys = [ts.iloc[0]], [y.iloc[0]]
    for i in range(1, len(ts)):
        if (ts.iloc[i] - ts.iloc[i - 1]).total_seconds() > limit:
            xs.append(ts.iloc[i - 1] + (ts.iloc[i] - ts.iloc[i - 1]) / 2)
            ys.append(None)
        xs.append(ts.iloc[i])
        ys.append(y.iloc[i])
    return xs, ys


def _gap_breaks(ts: pd.Series, min_gap_s: float = 900, max_values: int = 4000):
    """Danh sách rangebreaks để NÉN các khoảng thiết bị im lặng lâu (> 15 phút) trên trục thời gian.

    Plotly chỉ nén được theo từng bước đều nhau, nên liệt kê từng phút nằm trong khoảng trống (tối đa `max_values`).
    """
    ts = ts.reset_index(drop=True)
    vals = []
    for i in range(1, len(ts)):
        a, b = ts.iloc[i - 1], ts.iloc[i]
        if (b - a).total_seconds() > min_gap_s:
            vals.extend(pd.date_range(a.ceil("min") + pd.Timedelta(minutes=1), b.floor("min") - pd.Timedelta(minutes=1), freq="min"))
    if not vals or len(vals) > max_values:
        return []
    return [dict(values=[v.strftime("%Y-%m-%d %H:%M:%S") for v in vals], dvalue=60_000)]


def _count_axis(fig, vmax):
    vmax = float(vmax) if pd.notna(vmax) else 1.0
    fig.update_yaxes(range=[0, max(1.0, vmax) * 1.3], rangemode="tozero")
    if vmax <= 6:
        fig.update_yaxes(dtick=1)


def _bucket_axis(fig, freq):
    fig.update_xaxes(type="date", tickformat="%H:%M" if freq == "h" else "%d/%m")


# ---------------------------------------------------------------- mức khí
def gas_chart(readings: pd.DataFrame, delta: float = 400):
    """Mức khí MQ-135 (đường xanh) so với mức nền (đường đứt). Vùng tô = khí cao hơn nền.

    Mức nền do ESP32 đo lúc khởi động; backend chỉ lưu `gas_threshold` = nền + MQ_DELTA nên nền = gas_threshold - delta.
    """
    df = readings.dropna(subset=["gas"]) if "gas" in readings.columns else readings.iloc[0:0]
    if df.empty:
        return empty("Chưa có số đo khí trong khoảng này")
    df = df.reset_index(drop=True)
    has_base = "gas_threshold" in df.columns and df["gas_threshold"].notna().any()
    base = (df["gas_threshold"].ffill().bfill() - delta) if has_base else None

    fig = go.Figure()
    xb = None
    if base is not None:
        xb, yb = _break_gaps(_nv(df["ts"]), base)
        fig.add_trace(go.Scatter(x=xb, y=yb, mode="lines", connectgaps=False, name=f"Mức nền ({base.iloc[-1]:.0f})",
                                 line=dict(color="#E8913A", width=2, dash="dash", shape="hv"),
                                 hovertemplate="%{y:.0f}<extra>Nền</extra>"))
    xg, yg = _break_gaps(_nv(df["ts"]), df["gas"])
    fig.add_trace(go.Scatter(x=xg, y=yg, mode="lines+markers" if len(df) <= 300 else "lines", connectgaps=False,
                             name="Mức khí", line=dict(color=C_GAS, width=2.5), marker=dict(size=5),
                             fill="tonexty" if base is not None else None, fillcolor="rgba(47,127,211,0.18)",
                             hovertemplate="%{y:.0f}<extra>Khí</extra>"))

    lo = float(min(df["gas"].min(), base.min() if base is not None else df["gas"].min()))
    hi = float(max(df["gas"].max(), base.max() if base is not None else df["gas"].max()))
    pad = max(100.0, 0.15 * (hi - lo))                 # luôn chừa biên để đường phẳng vẫn nhìn thấy
    _layout(fig)
    fig.update_xaxes(type="date", tickformat="%H:%M<br>%d/%m", tickangle=0, nticks=7,   # BẮT BUỘC: không để Plotly tự đoán kiểu trục
                     rangebreaks=_gap_breaks(_nv(df["ts"])))                            # nén khoảng im lặng dài
    fig.update_yaxes(title_text="ADC", range=[max(0.0, lo - pad), hi + pad])
    return fig


# ---------------------------------------------------------------- màu nước
def color_name(r: float, g: float, b: float) -> str:
    """Gọi tên màu gần đúng để người xem biết nước đang màu gì."""
    h, sat, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    deg = h * 360
    if v < 0.25:
        return "Tối"
    if sat < 0.18:
        return "Trắng" if v > 0.7 else "Xám"
    if deg < 15 or deg >= 345:
        return "Đỏ / hồng"
    if deg < 70:
        if v < 0.6:
            return "Nâu"
        return "Cam" if deg < 35 else "Vàng"
    if deg < 170:
        return "Xanh lá"
    if deg < 260:
        return "Xanh nước"
    return "Tím"


def color_runs(readings: pd.DataFrame, tol: float = 28.0, gap_factor: float = 6, min_gap_s: float = 300) -> list[dict]:
    """Gộp các số đo liên tiếp có màu gần nhau (khoảng cách RGB <= tol so với màu TB của đoạn) thành từng đoạn màu.

    - Một đoạn mới bắt đầu khi màu đổi rõ rệt, hoặc khi thiết bị im lặng lâu (> max(5 phút, 6 chu kỳ lấy mẫu)).
    - Số đo lệch nhẹ đúng 1 mẫu rồi quay lại (nhiễu cảm biến) bị bỏ qua; lệch LỚN (đổi màu thật) thì giữ.
    - Cuối cùng gộp lại các đoạn liền kề có màu TB gần nhau để không bị chia vụn.
    """
    if not {"r", "g", "b"} <= set(readings.columns):
        return []
    df = readings.dropna(subset=["r", "g", "b"]).sort_values("ts")
    if df.empty:
        return []
    arr = df[["r", "g", "b"]].astype(float).clip(0, 255).to_numpy()
    ts = df["ts"].reset_index(drop=True)
    diffs = ts.diff().dt.total_seconds().dropna()
    step = float(diffs.median()) if len(diffs) else 60.0
    gap_s = max(min_gap_s, gap_factor * step)

    def dist(a, b):
        return float(np.linalg.norm(a - b))

    def ok_gap(i, j):
        return (ts.iloc[j] - ts.iloc[i]).total_seconds() <= gap_s

    runs: list[dict] = []
    for i, c in enumerate(arr):
        t = ts.iloc[i]
        cur = runs[-1] if runs else None
        if cur is not None and ok_gap_t(cur["last"], t, gap_s):
            mean = cur["sum"] / cur["n"]
            d = dist(mean, c)
            if d <= tol:
                cur["sum"] += c
                cur["n"] += 1
                cur["last"] = t
                continue
            nxt_back = i + 1 < len(arr) and ok_gap(i, i + 1) and dist(mean, arr[i + 1]) <= tol
            if d <= 2.5 * tol and nxt_back:      # nhiễu 1 mẫu rồi quay lại
                cur["last"] = t
                continue
        runs.append({"start": t, "last": t, "sum": c.copy(), "n": 1})

    merged = True
    while merged and len(runs) > 1:               # gộp các đoạn liền kề (không bị ngắt quãng) có màu TB gần nhau
        merged = False
        for k in range(len(runs) - 1):
            a, b = runs[k], runs[k + 1]
            if ok_gap_t(a["last"], b["start"], gap_s) and dist(a["sum"] / a["n"], b["sum"] / b["n"]) <= tol:
                a["sum"] = a["sum"] + b["sum"]
                a["n"] += b["n"]
                a["last"] = b["last"]
                del runs[k + 1]
                merged = True
                break

    for rn in runs:
        rn["end"] = rn["last"] + pd.Timedelta(seconds=step)
        rn["rgb"] = tuple(int(round(x)) for x in rn["sum"] / rn["n"])
    return runs


def ok_gap_t(t_prev, t_next, gap_s: float) -> bool:
    return (t_next - t_prev).total_seconds() <= gap_s


def rgb_strip(readings: pd.DataFrame, max_runs: int = 24):
    """Dải màu nước: mỗi ô = một đoạn màu (rộng bằng nhau cho dễ nhìn), dưới ô là giờ bắt đầu.

    Dữ liệu thật thường thưa và ngắt quãng, nên KHÔNG vẽ theo trục thời gian liên tục (các đoạn sẽ co thành vạch mảnh).
    Thời lượng và RGB xem ở nhãn trong ô / khi rê chuột.
    """
    runs = color_runs(readings)
    if not runs:
        return empty("Chưa có số đo màu trong khoảng này", h=200)
    runs = runs[-max_runs:]
    k = len(runs)

    colors, hover, texts, tcols, ticks, agg = [], [], [], [], [], {}
    prev_day = None
    for rn in runs:
        r, g, b = rn["rgb"]
        name = color_name(r, g, b)
        dur = (rn["end"] - rn["start"]).total_seconds()
        colors.append(f"rgb({r},{g},{b})")
        hover.append(f"{name}<br>{rn['start']:%d/%m %H:%M} – {rn['end']:%H:%M} ({_fmt_dur(dur)})<br>RGB({r}, {g}, {b})")
        texts.append(f"{name}<br>{_fmt_dur(dur)}" if k <= 10 else "")
        tcols.append("#111" if 0.299 * r + 0.587 * g + 0.114 * b > 140 else "#fff")
        day = rn["start"].strftime("%d/%m")
        ticks.append(rn["start"].strftime("%H:%M") + (f"<br>{day}" if day != prev_day else ""))
        prev_day = day
        a = agg.setdefault(name, [0.0, np.zeros(3)])
        a[0] += dur
        a[1] += np.array(rn["rgb"]) * dur

    fig = go.Figure(go.Bar(
        x=list(range(k)), y=[1] * k, width=1.0,
        marker=dict(color=colors, line=dict(width=1.5, color="rgba(0,0,0,0.35)")),
        text=texts, textposition="inside", insidetextanchor="middle", textfont=dict(color=tcols, size=13),
        hovertext=hover, hoverinfo="text", showlegend=False,
    ))
    for name, (dur, wsum) in sorted(agg.items(), key=lambda kv: -kv[1][0]):
        r, g, b = (wsum / dur).round().astype(int)
        fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name=name,
                                 marker=dict(symbol="square", size=13, color=f"rgb({r},{g},{b})",
                                             line=dict(width=1, color="#888"))))
    fig.update_layout(height=200, margin=dict(l=8, r=8, t=10, b=8), bargap=0, hovermode="closest",
                      legend=dict(orientation="h", y=-0.35, x=0))
    fig.update_yaxes(visible=False, range=[0, 1])
    fig.update_xaxes(tickmode="array", tickvals=list(range(k)), ticktext=ticks, range=[-0.5, k - 0.5],
                     tickfont=dict(size=11), showgrid=False)
    return fig


# ---------------------------------------------------------------- thống kê theo giờ / ngày
def usage_counts(series: pd.Series, freq: str):
    if series.sum() == 0:
        return empty("Chưa có lượt sử dụng trong khoảng này")
    fig = go.Figure(go.Bar(x=_nv(series.index), y=series.values, name="Số lần", marker_color=C_USE,
                           text=[f"{int(v)}" if v else "" for v in series.values], textposition="outside",
                           cliponaxis=False, hovertemplate="%{y} lần<extra></extra>"))
    _layout(fig, legend=False)
    _count_axis(fig, series.max())
    _bucket_axis(fig, freq)
    fig.update_yaxes(title_text="lần")
    return fig


def avg_sit(series: pd.Series, freq: str):
    if series.notna().sum() == 0:
        return empty("Chưa có phiên nào trong khoảng này")
    minutes = series / 60
    fig = go.Figure(go.Bar(
        x=_nv(series.index), y=minutes.values, name="Ngồi TB", marker_color=C_SIT,
        text=[_mmss(v) if pd.notna(v) else "" for v in series.values], textposition="outside", cliponaxis=False,
        customdata=[_mmss(v) if pd.notna(v) else "" for v in series.values],
        hovertemplate="%{customdata} (phút:giây)<extra></extra>"))
    _layout(fig, legend=False)
    _count_axis(fig, minutes.max())
    _bucket_axis(fig, freq)
    fig.update_yaxes(title_text="phút", dtick=None)
    return fig


def detect_and_flush(detect: pd.Series, flush: pd.Series, freq: str):
    if detect.sum() == 0 and flush.sum() == 0:
        return empty("Chưa có phát hiện hay lần xả nào trong khoảng này")
    x = _nv(detect.index)
    fig = go.Figure([
        go.Bar(x=x, y=detect.values, name="Phát hiện", marker_color=C_DETECT,
               text=[f"{int(v)}" if v else "" for v in detect.values], textposition="outside", cliponaxis=False),
        go.Bar(x=x, y=flush.values, name="Xả nước", marker_color=C_FLUSH,
               text=[f"{int(v)}" if v else "" for v in flush.values], textposition="outside", cliponaxis=False),
    ])
    fig.update_layout(barmode="group")
    _layout(fig)
    _count_axis(fig, max(detect.max(), flush.max()))
    _bucket_axis(fig, freq)
    fig.update_yaxes(title_text="lần")
    return fig


def water(series: pd.Series, freq: str):
    if series.sum() == 0:
        return empty("Chưa có lần xả nào trong khoảng này")
    fig = go.Figure(go.Bar(x=_nv(series.index), y=series.values, name="Nước", marker_color=C_WATER,
                           text=[f"{v:g}" if v else "" for v in series.values], textposition="outside",
                           cliponaxis=False, hovertemplate="%{y:g} lít<extra></extra>"))
    _layout(fig, legend=False)
    _count_axis(fig, series.max())
    _bucket_axis(fig, freq)
    fig.update_yaxes(title_text="lít", dtick=None)
    return fig


# ---------------------------------------------------------------- lịch sử phiên
def sessions_timeline(sessions: pd.DataFrame):
    """Mỗi dòng là một ngày, trục ngang là giờ trong ngày; mỗi thanh là một phiên (nâu = có phát hiện)."""
    if sessions.empty or "sit_seconds" not in sessions.columns:
        return empty("Chưa có phiên nào trong khoảng này", h=160)
    s = sessions.copy()
    s["day"] = s["ts"].dt.strftime("%d/%m")
    sec0 = (s["ts"] - s["ts"].dt.normalize()).dt.total_seconds()
    true_dur = s["sit_seconds"].fillna(0).astype(float)
    vis = np.minimum(np.maximum(true_dur, 300), 86400 - sec0)      # tối thiểu 5 phút để nhìn thấy; hover ghi thời gian thật
    det = s["detected"].fillna(False).astype(bool) if "detected" in s.columns else pd.Series(False, index=s.index)
    days = sorted(s["day"].unique(), key=lambda d: (d[3:], d[:2]), reverse=True)

    fig = go.Figure()
    for flag, name, color in ((False, "Không phát hiện", "#4C9BE8"), (True, "Có phát hiện", C_DETECT)):
        m = det == flag
        if not m.any():
            continue
        fig.add_trace(go.Bar(
            y=s.loc[m, "day"], x=vis[m], base=sec0[m], orientation="h", name=name, marker_color=color,
            customdata=np.stack([s.loc[m, "ts"].dt.strftime("%H:%M"), true_dur[m].map(_mmss)], axis=1),
            hovertemplate="Vào %{customdata[0]} · ngồi %{customdata[1]}<extra></extra>"))
    fig.update_layout(barmode="overlay", height=min(560, 90 + 30 * len(days)), hovermode="closest",
                      margin=dict(l=8, r=8, t=34, b=8), legend=dict(orientation="h", y=1.0, yanchor="bottom", x=0))
    fig.update_xaxes(range=[0, 86400], tickvals=list(range(0, 86401, 10800)),
                     ticktext=[f"{h:02d}:00" for h in range(0, 25, 3)])
    fig.update_yaxes(categoryorder="array", categoryarray=days, autorange="reversed")
    return fig