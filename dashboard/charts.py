from __future__ import annotations

import colorsys

import numpy as np
import pandas as pd
import plotly.graph_objects as go

H = 260


def _style(fig, freq=None, ytitle=None):
    fig.update_layout(
        height=H, margin=dict(l=8, r=8, t=8, b=8),
        legend=dict(orientation="h", y=-0.25, x=0), hovermode="x unified",
    )
    fig.update_yaxes(title_text=ytitle, rangemode="tozero")
    if freq:
        fig.update_xaxes(tickformat="%H:%M" if freq == "h" else "%d/%m")
    return fig


def empty(msg="Chưa có dữ liệu"):
    fig = go.Figure()
    fig.add_annotation(text=msg, showarrow=False, font=dict(size=14))
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    fig.update_layout(height=H, margin=dict(l=8, r=8, t=8, b=8))
    return fig


def gas_vs_threshold(readings: pd.DataFrame, threshold: float):
    if readings.empty or "gas" not in readings:
        return empty()
    fig = go.Figure(go.Scatter(x=readings["ts"], y=readings["gas"], mode="lines", name="Mức khí MQ-135"))
    thr = readings["gas_threshold"].dropna().iloc[-1] if "gas_threshold" in readings and readings["gas_threshold"].notna().any() else threshold
    fig.add_hline(y=thr, line_dash="dash", line_color="#d9534f", annotation_text=f"Ngưỡng {thr:g}")
    return _style(fig, ytitle="ADC")


def color_name(r: float, g: float, b: float) -> str:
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


def _fmt_dur(sec: float) -> str:
    m = round(sec / 60)
    return f"{m} phút" if m < 60 else f"{m // 60} giờ {m % 60:02d} phút" if m % 60 else f"{m // 60} giờ"


def color_segments(readings: pd.DataFrame, tol: float = 30, target_bins: int = 150) -> list[dict]:
    """Gom số đo thành các đoạn màu: trung bình theo bin, rồi gộp các bin liền kề có màu gần nhau (khoảng cách < tol)."""
    if readings.empty or not {"r", "g", "b"}.issubset(readings.columns):
        return []
    df = readings.dropna(subset=["r", "g", "b"])
    if df.empty:
        return []
    span = (df["ts"].iloc[-1] - df["ts"].iloc[0]).total_seconds()
    step = max(300, int(span / target_bins // 60 + 1) * 60)
    base = df[["r", "g", "b"]].median().to_numpy(dtype=float)            # màu nền (nước bình thường)
    dist = np.linalg.norm(df[["r", "g", "b"]].to_numpy(dtype=float) - base, axis=1)
    rows = []
    for t, grp in df.assign(_d=dist).set_index("ts").resample(f"{step}s"):
        if grp.empty:
            continue
        if grp["_d"].max() > 40:   # có số đo lệch hẳn khỏi nền: lấy màu lệch nhất để sự kiện ngắn (vàng, nâu) không bị hoà vào nền
            rows.append((t, *grp.loc[grp["_d"].idxmax(), ["r", "g", "b"]].to_numpy(dtype=float)))
        else:
            rows.append((t, *grp[["r", "g", "b"]].mean().to_numpy(dtype=float)))
    bins = pd.DataFrame(rows, columns=["ts", "r", "g", "b"]).set_index("ts")
    segs: list[dict] = []
    for t, row in bins.iterrows():
        rgb = row.to_numpy(dtype=float)
        cur = segs[-1] if segs else None
        gap = cur is not None and (t - cur["end"]).total_seconds() > step * 1.5
        if cur is not None and not gap and np.linalg.norm(cur["sum"] / cur["w"] - rgb) <= tol:
            cur["sum"] += rgb
            cur["w"] += 1
            cur["end"] = t + pd.Timedelta(seconds=step)
        else:
            segs.append({"start": t, "end": t + pd.Timedelta(seconds=step), "sum": rgb.copy(), "w": 1})
    for sg in segs:
        sg["rgb"] = tuple(int(round(x)) for x in sg["sum"] / sg["w"])
        sg["step"] = step
    return segs


def rgb_over_time(readings: pd.DataFrame):
    """Dải màu theo thời gian: các khối màu lớn, có tên màu; màu của khối = trung bình R, G, B trong khối."""
    segs = color_segments(readings)
    if not segs:
        return empty()
    t0, t1 = segs[0]["start"], segs[-1]["end"]
    total = (t1 - t0).total_seconds()
    xs, ws, colors, hover, texts, tcolors, agg = [], [], [], [], [], [], {}
    for sg in segs:
        dur = (sg["end"] - sg["start"]).total_seconds()
        r, g, b = sg["rgb"]
        name = color_name(r, g, b)
        xs.append(sg["start"] + (sg["end"] - sg["start"]) / 2)
        ws.append(dur * 1000)
        colors.append(f"rgb({r},{g},{b})")
        when = f"{sg['start']:%d/%m %H:%M} – {sg['end']:%H:%M}"
        when += f" ({_fmt_dur(dur)})" if sg["step"] <= 600 else " (xấp xỉ)"
        hover.append(f"{name}<br>{when}<br>RGB({r}, {g}, {b})")
        agg.setdefault(name, [0.0, np.zeros(3)])
        agg[name][0] += dur
        agg[name][1] += np.array(sg["rgb"]) * dur
        texts.append("")
        tcolors.append("#111" if 0.299 * r + 0.587 * g + 0.114 * b > 140 else "#fff")
    fig = go.Figure(go.Bar(
        x=xs, y=[1] * len(xs), width=ws, marker=dict(color=colors, line=dict(width=0)),
        text=texts, textposition="inside", insidetextanchor="middle",
        textfont=dict(color=tcolors, size=13), hovertext=hover, hoverinfo="text", showlegend=False,
    ))
    for name, (dur, wsum) in sorted(agg.items(), key=lambda kv: -kv[1][0]):   # chú giải: tên màu + ô màu
        r, g, b = (wsum / dur).round().astype(int)
        fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name=name,
                                 marker=dict(symbol="square", size=12, color=f"rgb({r},{g},{b})",
                                             line=dict(width=1, color="#888"))))
    fig.update_layout(height=H, margin=dict(l=8, r=8, t=8, b=8), bargap=0, hovermode="closest",
                      legend=dict(orientation="h", y=-0.2, x=0))
    fig.update_yaxes(visible=False, range=[0, 1])
    fig.update_xaxes(tickformat="%H:%M" if total <= 36 * 3600 else "%d/%m %H:%M")
    return fig


def usage_counts(series: pd.Series, freq: str):
    fig = go.Figure(go.Bar(x=series.index, y=series.values, name="Số lần sử dụng", marker_color="#6c757d"))
    return _style(fig, freq, "lần")


def avg_sit(series: pd.Series, freq: str):
    if series.notna().sum() == 0:
        return empty()
    fig = go.Figure(go.Scatter(x=series.index, y=series.values / 60, mode="lines+markers",
                               connectgaps=True, name="Ngồi TB"))
    return _style(fig, freq, "phút")


def detect_and_flush(detect: pd.Series, flush: pd.Series, freq: str):
    fig = go.Figure([
        go.Bar(x=detect.index, y=detect.values, name="Phát hiện", marker_color="#8d6e63"),
        go.Bar(x=flush.index, y=flush.values, name="Xả nước", marker_color="#4fc3f7"),
    ])
    fig.update_layout(barmode="group")
    return _style(fig, freq, "lần")


def water(series: pd.Series, freq: str):
    fig = go.Figure(go.Bar(x=series.index, y=series.values, name="Nước ước tính", marker_color="#26a69a"))
    return _style(fig, freq, "lít")