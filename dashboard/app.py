from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datetime import datetime, timedelta, timezone  # noqa: E402

import pandas as pd  # noqa: E402
import requests  # noqa: E402
import streamlit as st  # noqa: E402
from streamlit.errors import StreamlitAPIException  # noqa: E402

from common import config  # noqa: E402
from common.status import device_view, iso, parse_dt  # noqa: E402
from common.store import get_store  # noqa: E402
from dashboard import analytics as A  # noqa: E402
from dashboard import charts as C  # noqa: E402
from dashboard.data import WINDOW_DAYS, DataHub  # noqa: E402

st.set_page_config(page_title="Super Toilet", layout="wide")
DEV = config.DEVICE_ID
MOCK = config.MOCK_MODE


@st.cache_resource
def store():
    return get_store()


@st.cache_resource
def hub() -> DataHub:
    """Một DataHub dùng chung cho mọi phiên xem: đọc Firestore tăng dần, cache `DATA_TTL_S` giây."""
    return DataHub(store(), DEV, ttl=config.DATA_TTL_S)


def load(name: str) -> pd.DataFrame:
    return A.localize(hub().get(name))


@st.cache_data(ttl=120, show_spinner=False)
def load_range(name: str, start_iso: str) -> pd.DataFrame:
    """Đọc thẳng từ store cho khoảng cũ hơn cửa sổ của DataHub (trang Lịch sử)."""
    return A.localize(store().query(DEV, name, pd.Timestamp(start_iso).to_pydatetime()))


def flash(msg: str):
    """Lưu thông báo để hiện sau khi làm mới lại fragment (toast hiện ngay sẽ bị rerun xoá)."""
    st.session_state["flash"] = (msg)


def mock_flush():
    now = datetime.now(timezone.utc)
    store().add_docs(DEV, "events", [{"ts": now, "type": "flush", "source": "mock"}])
    store().update_status(DEV, last_flush_at=iso(now))
    hub().invalidate()
    flash("[Mock] Đã ghi 1 lần xả nước")


def mock_detect():
    now = datetime.now(timezone.utc)
    info = {"gas": 560.0, "r": 118.0, "g": 86.0, "b": 54.0}
    store().add_docs(DEV, "events", [{"ts": now, "type": "detect", **info}])
    store().update_status(DEV, last_detect={"ts": iso(now), **info})
    hub().invalidate()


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
    if store().kind == "firestore":
        st.caption("Nguồn dữ liệu: Firebase Firestore")
    else:
        st.caption("Nguồn dữ liệu: Local (demo)")
        if not MOCK:
            st.warning("Chưa thấy serviceAccountKey.json nên đang đọc dữ liệu local, KHÔNG phải Firebase.")
    if st.button("Làm mới dữ liệu", width="stretch"):
        hub().invalidate()
        load_range.clear()
    if MOCK:
        st.divider()
        st.caption("Chế độ MOCK: thiết bị giả, dữ liệu mẫu")
        seated = st.toggle("Giả lập có người ngồi", value=bool(store().get_status(DEV).get("occupied")))
        if seated != bool(store().get_status(DEV).get("occupied")):
            store().update_status(DEV, occupied=seated)
        if st.button("Giả lập phát hiện", width="stretch"):
            mock_detect()


def current_color(status: dict, readings: pd.DataFrame):
    """Màu nước hiện tại: ưu tiên bản tin heartbeat mới nhất, không có thì lấy số đo cuối."""
    lt = status.get("latest") or {}
    try:
        return int(lt["r"]), int(lt["g"]), int(lt["b"])
    except (KeyError, TypeError, ValueError):
        pass
    if not readings.empty and {"r", "g", "b"} <= set(readings.columns):
        last = readings.dropna(subset=["r", "g", "b"])
        if not last.empty:
            r = last.iloc[-1]
            return int(r["r"]), int(r["g"]), int(r["b"])
    return None


# ---------------------------------------------------------------- tổng quan
@st.fragment(run_every=config.DASH_REFRESH_S)
def live(period: str):
    if "flash" in st.session_state:
        msg = st.session_state.pop("flash")
        st.toast(msg)
    now = A.local_now()
    since, freq = A.period_range(period, now)
    status = store().get_status(DEV)
    if MOCK:  # thiết bị giả luôn online
        status = {**status, "last_seen": iso(datetime.now(timezone.utc))}
    view = device_view(status, now)

    try:
        sessions_all, events_all, readings_all = load("sessions"), load("events"), load("readings")
    except Exception as e:  # noqa: BLE001  (mất mạng, sai quyền Firestore, thiếu credentials...)
        st.error(f"Không đọc được dữ liệu từ {store().kind}: {e}")
        return
    sessions, events = A.from_time(sessions_all, since), A.from_time(events_all, since)
    readings = A.from_time(readings_all, A.sensor_since(period, now))
    open_since = parse_dt(status.get("occupied_since")) if view["occupied"] else None

    fetched = hub().fetched_at()
    st.caption(f"Cập nhật lúc {now:%H:%M:%S} · Thiết bị {'🟢 Online' if view['online'] else '🔴 Offline'}"
               + (f" · dữ liệu lấy lúc {fetched.astimezone(now.tzinfo):%H:%M:%S}" if fetched else ""))

    c1, c2 = st.columns(2)
    with c1:
        with st.container(border=True, height=200):
            st.caption("Có người sử dụng")
            st.markdown(f"## {'Có' if view['occupied'] else 'Không'}")
            if open_since:
                st.caption(f"Đã ngồi {A.fmt_mmss((now - open_since).total_seconds())} · từ cảm biến lực FSR")
            else:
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
            icon="⚠️",
        )

    k = A.kpis(sessions, events)
    m1, m2, m3 = st.columns(3)
    m1.metric("Tần suất sử dụng", f"{k['usage']} lần", A.PERIOD_LABEL[period], delta_color="off")
    m2.metric("Lượng nước tiêu thụ", f"{k['water_l']:g} lít", "ước tính", delta_color="off")
    m3.metric("Thời gian sử dụng TB", A.fmt_mmss(k["avg_sit_s"]), "trung bình mỗi lần", delta_color="off")

    def card(title, fig, key, caption=None):
        with st.container(border=True):
            st.markdown(f"**{title}**")
            if caption:
                st.caption(caption)
            st.plotly_chart(fig, width="stretch", key=f"chart_{key}")

    hours = A.SENSOR_HOURS[period]
    st.subheader("Cảm biến")
    card(f"Mức khí MQ-135 so với ngưỡng ({hours} giờ gần nhất)",
         C.gas_chart(readings, A.from_time(sessions_all, A.sensor_since(period, now)), events_all, config.GAS_THRESHOLD),
         "gas", "Nền xám: có người ngồi · ngôi sao: ESP32 kết luận “phát hiện” · đường đứt: ngưỡng mùi")

    with st.container(border=True):
        st.markdown(f"**Màu nước trong bồn ({hours} giờ gần nhất)**")
        left, right = st.columns([1, 5])
        with left:
            cur = current_color(status, readings)
            if cur:
                st.markdown(f"<div style='height:78px;border-radius:10px;background:rgb{cur};"
                            f"border:1px solid rgba(128,128,128,.45)'></div>", unsafe_allow_html=True)
                st.caption(f"Hiện tại: **{C.color_name(*cur)}**  \nRGB({cur[0]}, {cur[1]}, {cur[2]})")
            else:
                st.caption("Chưa có số đo màu")
        with right:
            st.caption("Mỗi ô là một đoạn màu liên tục (giờ bắt đầu ghi dưới ô); rê chuột để xem thời lượng và RGB.")
            st.plotly_chart(C.rgb_strip(readings), width="stretch", key="chart_rgb")

    st.subheader("Thống kê")
    idx = A.bucket_index(since, now, freq)
    usage = A.count_by_bucket(sessions, idx, freq)
    sit = A.mean_by_bucket(sessions, "sit_seconds", idx, freq)
    detect = A.count_by_bucket(A.events_of(events, "detect"), idx, freq)
    flush = A.count_by_bucket(A.events_of(events, "flush"), idx, freq)
    water = flush * config.WATER_PER_FLUSH_L
    unit = "giờ" if freq == "h" else "ngày"

    r1 = st.columns(2)
    with r1[0]:
        card(f"Số lần sử dụng theo {unit}", C.usage_counts(usage, freq), "usage")
    with r1[1]:
        card("Thời gian ngồi trung bình", C.avg_sit(sit, freq), "sit")
    r2 = st.columns(2)
    with r2[0]:
        card("Số lần phát hiện và số lần xả", C.detect_and_flush(detect, flush, freq), "detflush")
    with r2[1]:
        card("Lượng nước tiêu hao ước tính", C.water(water, freq), "water")

    with st.container(border=True):
        st.markdown("**Lịch sử phiên gần đây**")
        st.dataframe(A.sessions_table(sessions_all, 6, open_since, now), hide_index=True, width="stretch")
    with st.container(border=True):
        st.markdown("**Sự kiện gần đây**")
        st.write(A.recent_events_text(events_all))


def history_page():
    st.title("Lịch sử sử dụng")
    now = A.local_now()
    today = now.date()
    rng = st.date_input("Khoảng ngày", value=(today - timedelta(days=6), today), max_value=today)
    if not (isinstance(rng, tuple) and len(rng) == 2):
        st.info("Chọn ngày bắt đầu và ngày kết thúc.")
        return
    start = pd.Timestamp(rng[0], tz=config.TZ)
    end = pd.Timestamp(rng[1], tz=config.TZ) + pd.Timedelta(days=1)

    try:
        if (now - start.to_pydatetime()).days < WINDOW_DAYS["sessions"] - 1:     # còn trong cửa sổ của DataHub
            sessions, events = load("sessions"), load("events")
        else:
            sessions, events = load_range("sessions", start.isoformat()), load_range("events", start.isoformat())
    except Exception as e:  # noqa: BLE001
        st.error(f"Không đọc được dữ liệu từ {store().kind}: {e}")
        return
    sessions, events = A.from_time(sessions, start), A.from_time(events, start)
    sessions = sessions[sessions["ts"] < end] if not sessions.empty else sessions
    events = events[events["ts"] < end] if not events.empty else events

    k = A.kpis(sessions, events)
    a, b, c, d = st.columns(4)
    a.metric("Số phiên", k["usage"])
    b.metric("Có phát hiện", int(sessions["detected"].fillna(False).astype(bool).sum())
             if "detected" in sessions.columns and not sessions.empty else 0)
    c.metric("Lượng nước ước tính", f"{k['water_l']:g} lít")
    d.metric("Ngồi trung bình", A.fmt_mmss(k["avg_sit_s"]))

    with st.container(border=True):
        st.markdown("**Các phiên theo giờ trong ngày**")
        st.caption("Mỗi thanh là một phiên (nâu = có phát hiện). Phiên ngắn được vẽ dày tối thiểu 5 phút cho dễ thấy; "
                   "rê chuột để xem thời gian ngồi thật.")
        st.plotly_chart(C.sessions_timeline(sessions), width="stretch", key="chart_timeline")

    only = st.checkbox("Chỉ hiện phiên có phát hiện")
    status = store().get_status(DEV)
    open_since = parse_dt(status.get("occupied_since")) if status.get("occupied") and rng[1] == today else None
    table = A.sessions_table(sessions, open_since=open_since, now=now, only_detected=only)
    st.dataframe(table, hide_index=True, width="stretch")
    st.download_button("Tải CSV", table.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"lich_su_{rng[0]}_{rng[1]}.csv", mime="text/csv")
    with st.expander("Sự kiện trong khoảng này"):
        if events.empty or "type" not in events.columns:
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