from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datetime import datetime, timezone  # noqa: E402

import pandas as pd  # noqa: E402
import requests  # noqa: E402
import streamlit as st  # noqa: E402
from streamlit.errors import StreamlitAPIException  # noqa: E402

from common import config  # noqa: E402
from common.status import device_view, iso  # noqa: E402
from common.store import get_store  # noqa: E402
from dashboard import analytics as A  # noqa: E402
from dashboard import charts as C  # noqa: E402

st.set_page_config(page_title="Super Toilet", layout="wide")
DEV = config.DEVICE_ID
MOCK = config.MOCK_MODE 


@st.cache_resource
def store():
    return get_store()


@st.cache_data(ttl=120, show_spinner=False)
def load(collection: str, since_iso: str) -> pd.DataFrame:
    df = store().query(DEV, collection, pd.Timestamp(since_iso).to_pydatetime())
    return A.localize(df)


def flash(msg: str):
    """Lưu thông báo để hiện sau khi làm mới lại fragment (toast hiện ngay sẽ bị rerun xoá)."""
    st.session_state["flash"] = (msg)


def mock_flush():
    now = datetime.now(timezone.utc)
    store().add_docs(DEV, "events", [{"ts": now, "type": "flush", "source": "mock"}])
    store().update_status(DEV, last_flush_at=iso(now))
    load.clear()
    flash("[Mock] Đã ghi 1 lần xả nước")


def mock_detect():
    now = datetime.now(timezone.utc)
    info = {"gas": 560.0, "r": 118.0, "g": 86.0, "b": 54.0}
    store().add_docs(DEV, "events", [{"ts": now, "type": "detect", **info}])
    store().update_status(DEV, last_detect={"ts": iso(now), **info})
    load.clear()


def call_flush():
    if MOCK:
        return mock_flush()
    headers = {"X-API-Key": config.API_KEY} if config.API_KEY else {}
    try:
        r = requests.post(f"{config.API_URL}/api/flush", headers=headers, timeout=5)
    except requests.RequestException:
        flash("Không kết nối được backend")
        return
    if r.ok:
        flash("Đã gửi lệnh xả nước tới thiết bị")
    else:
        detail = r.json().get("detail", {}) if r.headers.get("content-type", "").startswith("application/json") else {}
        flash(detail.get("message", f"Lỗi {r.status_code}"))


# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.markdown("### Super Toilet Dashboard")
    page = st.radio("Điều hướng", ["Tổng quan", "Lịch sử sử dụng"], label_visibility="collapsed", key="page")
    st.caption(f"Thiết bị: {DEV}")
    st.caption(f"Nguồn dữ liệu: {'Firebase Firestore' if store().kind == 'firestore' else 'Local (demo)'}")
    if MOCK:
        st.divider()
        st.caption("Chế độ MOCK: thiết bị giả, dữ liệu mẫu")
        seated = st.toggle("Giả lập có người ngồi", value=bool(store().get_status(DEV).get("occupied")))
        if seated != bool(store().get_status(DEV).get("occupied")):
            store().update_status(DEV, occupied=seated)
        if st.button("Giả lập phát hiện", width="stretch"):
            mock_detect()


# ---------------------------------------------------------------- tổng quan
@st.fragment(run_every=config.DASH_REFRESH_S)
def live(period: str):
    if "flash" in st.session_state:
        msg = st.session_state.pop("flash")
        st.toast(msg)
    now = A.local_now()
    since, freq = A.period_range(period, now)
    since_iso = since.isoformat()
    sensor_iso = A.sensor_since(since, now).isoformat()
    status = store().get_status(DEV)
    if MOCK:  # thiết bị giả luôn online
        status = {**status, "last_seen": iso(datetime.now(timezone.utc))}
    view = device_view(status, now)

    st.caption(f"Cập nhật lúc {now:%H:%M:%S} · Thiết bị {'🟢 Online' if view['online'] else '🔴 Offline'}")

    c1, c2 = st.columns(2)
    with c1:
        with st.container(border=True, height=200):
            st.caption("Có người sử dụng")
            st.markdown(f"## {'Có' if view['occupied'] else 'Không'}")
            st.caption("Từ cảm biến lực FSR")
    with c2:
        with st.container(border=True, height=200):
            st.caption("Trạng thái xả nước")
            st.markdown(f"## {'Đang xả' if view['flushing'] else 'Sẵn sàng'}")

            block = view["flush_block"]
            if st.button("Xả nước", key="flush", disabled=block is not None, width="stretch"):
                call_flush()
                try:
                    st.rerun(scope="fragment")
                except StreamlitAPIException:
                    st.rerun()

            if block:
                st.caption(block[1])

    if view["detect_recent"]:
        d = view["last_detect"]
        t = pd.Timestamp(d["ts"]).tz_convert(config.TZ)
        st.warning(
            f"**Phát hiện lúc {t:%H:%M}** · Mức khí {d.get('gas', '--'):g} · "
            f"Màu R {d.get('r', '--'):g} G {d.get('g', '--'):g} B {d.get('b', '--'):g}",
        )

    sessions = load("sessions", since_iso)
    events = load("events", since_iso)
    readings = load("readings", sensor_iso)
    k = A.kpis(sessions, events)

    m1, m2, m3 = st.columns(3)
    m1.metric("Tần suất sử dụng", f"{k['usage']} lần", A.PERIOD_LABEL[period], delta_color="off")
    m2.metric("Lượng nước tiêu thụ", f"{k['water_l']:g} lít", "ước tính", delta_color="off")
    m3.metric("Thời gian sử dụng TB", A.fmt_mmss(k["avg_sit_s"]), "trung bình mỗi lần", delta_color="off")

    st.subheader("Biểu đồ thống kê")
    idx = A.bucket_index(since, now, freq)
    usage = A.count_by_bucket(sessions, idx, freq)
    sit = A.mean_by_bucket(sessions, "sit_seconds", idx, freq)
    detect = A.count_by_bucket(A.events_of(events, "detect"), idx, freq)
    flush = A.count_by_bucket(A.events_of(events, "flush"), idx, freq)
    water = flush * config.WATER_PER_FLUSH_L

    def card(title, fig, key):
        with st.container(border=True):
            st.markdown(f"**{title}**")
            st.plotly_chart(fig, width="stretch", key=f"chart_{key}")

    r1 = st.columns(3)
    with r1[0]:
        card("Mức khí so với ngưỡng theo thời gian", C.gas_vs_threshold(readings, config.GAS_THRESHOLD), "gas")
    with r1[1]:
        card("Giá trị màu (R, G, B) theo thời gian", C.rgb_over_time(readings), "rgb")
    with r1[2]:
        card(f"Số lần sử dụng theo {'giờ' if freq == 'h' else 'ngày'}", C.usage_counts(usage, freq), "usage")
    r2 = st.columns(3)
    with r2[0]:
        card("Thời gian ngồi trung bình", C.avg_sit(sit, freq), "sit")
    with r2[1]:
        card("Số lần phát hiện và số lần xả", C.detect_and_flush(detect, flush, freq), "detflush")
    with r2[2]:
        card("Lượng nước tiêu hao ước tính", C.water(water, freq), "water")
    if period != "Ngày":
        st.caption(f"Biểu đồ cảm biến (khí, màu) hiển thị tối đa {A.SENSOR_MAX_DAYS} ngày gần nhất.")

    with st.container(border=True):
        st.markdown("**Lịch sử sử dụng gần đây**")
        st.dataframe(A.sessions_table(sessions, 5), hide_index=True, width="stretch")
    with st.container(border=True):
        st.markdown("**Sự kiện gần đây**")
        st.write(A.recent_events_text(events))


def history_page():
    st.title("Lịch sử sử dụng")
    today = A.local_now().date()
    rng = st.date_input("Khoảng ngày", value=(today - pd.Timedelta(days=6), today), max_value=today)
    if not (isinstance(rng, tuple) and len(rng) == 2):
        st.info("Chọn ngày bắt đầu và ngày kết thúc.")
        return
    start = pd.Timestamp(rng[0], tz=config.TZ)
    end = pd.Timestamp(rng[1], tz=config.TZ) + pd.Timedelta(days=1)
    sessions = load("sessions", start.isoformat())
    events = load("events", start.isoformat())
    sessions = sessions[sessions["ts"] < end] if not sessions.empty else sessions
    events = events[events["ts"] < end] if not events.empty else events

    k = A.kpis(sessions, events)
    a, b, c = st.columns(3)
    a.metric("Số lần sử dụng", k["usage"])
    b.metric("Lượng nước ước tính", f"{k['water_l']:g} lít")
    c.metric("Ngồi trung bình", A.fmt_mmss(k["avg_sit_s"]))

    table = A.sessions_table(sessions)
    st.dataframe(table, hide_index=True, width="stretch")
    st.download_button("Tải CSV", table.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"lich_su_{rng[0]}_{rng[1]}.csv", mime="text/csv")
    with st.expander("Sự kiện trong khoảng này"):
        if events.empty:
            st.write("Không có sự kiện")
        else:
            ev = events.sort_values("ts", ascending=False)
            st.dataframe(pd.DataFrame({"Thời điểm": ev["ts"].dt.strftime("%d/%m %H:%M:%S"),
                                       "Sự kiện": ev["type"].map(lambda t: A.EVENT_LABEL.get(t, t))}),
                         hide_index=True, width="stretch")


if page == "Tổng quan":
    head, sel = st.columns([3, 2])
    head.title("Tổng quan")
    period = sel.radio("Khoảng thời gian", list(A.PERIODS), horizontal=True, label_visibility="collapsed", key="period")
    live(period)
else:
    history_page()
