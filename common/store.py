"""Lớp lưu trữ (ID 4).

Cấu trúc Firestore:
  devices/{device_id}                      <- 1 doc trạng thái hiện tại (online, có người, đang xả, phiên đang mở...)
  devices/{device_id}/readings/{auto}      <- số đo định kỳ mỗi 2 phút: ts, gas, gas_threshold, r, g, b, force, led
  devices/{device_id}/events/{auto}        <- sự kiện: ts, type = detect | flush | flush_failed | seat_in | seat_out | long_sit
  devices/{device_id}/sessions/{auto}      <- từng lần sử dụng: ts(giờ vào), exit, sit_seconds, detected, flush_count, water_l

Mọi doc ở 3 collection con đều có trường `ts` (datetime UTC) để truy vấn theo thời gian.
Nếu không có file service account thì dùng LocalStore (JSON lines trong ./data) với cùng giao diện.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import pandas as pd

from . import config

COLLECTIONS = ("readings", "events", "sessions")
TIME_COLS = ("ts", "exit")


def _iso(o):
    if isinstance(o, datetime):
        return o.isoformat()
    raise TypeError(type(o))


def _to_frame(rows: list[dict], since: datetime | None, limit: int | None = None) -> pd.DataFrame:
    """rows -> DataFrame (ts UTC, đã sắp xếp). Mỗi dòng có `_id` để khử trùng khi đọc tăng dần."""
    df = pd.DataFrame(rows)
    if df.empty or "ts" not in df.columns:
        return pd.DataFrame({"ts": pd.to_datetime([], utc=True)})
    for c in TIME_COLS:
        if c in df.columns:
            df[c] = pd.to_datetime(df[c], utc=True, format="ISO8601", errors="coerce")
    df = df.dropna(subset=["ts"])
    if since is not None:
        df = df[df["ts"] >= pd.Timestamp(since)]
    df = df.sort_values("ts", kind="stable")
    if limit:
        df = df.tail(limit)
    return df.reset_index(drop=True)


class LocalStore:
    kind = "local"

    def __init__(self, root: Path | None = None):
        self.root = Path(root or config.DATA_DIR)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _dir(self, device_id: str) -> Path:
        d = self.root / device_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def get_status(self, device_id: str) -> dict:
        try:
            return json.loads((self._dir(device_id) / "status.json").read_text("utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def update_status(self, device_id: str, **fields) -> None:
        with self._lock:
            st = self.get_status(device_id)
            st.update(fields)
            p = self._dir(device_id) / "status.json"
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(st, ensure_ascii=False, default=_iso), "utf-8")
            os.replace(tmp, p)

    def add_docs(self, device_id: str, collection: str, docs: list[dict]) -> None:
        assert collection in COLLECTIONS
        with self._lock, open(self._dir(device_id) / f"{collection}.jsonl", "a", encoding="utf-8") as f:
            for d in docs:
                f.write(json.dumps(d, ensure_ascii=False, default=_iso) + "\n")

    def query(self, device_id: str, collection: str, since: datetime | None = None,
              limit: int | None = None) -> pd.DataFrame:
        p = self._dir(device_id) / f"{collection}.jsonl"
        rows = []
        if p.exists():
            for i, line in enumerate(p.read_text("utf-8").splitlines()):
                if line.strip():
                    d = json.loads(line)
                    d["_id"] = f"L{i}"
                    rows.append(d)
        return _to_frame(rows, since, limit)


class FirestoreStore:
    kind = "firestore"

    def __init__(self, cred):
        """cred: đường dẫn file service account JSON, hoặc dict đã parse (dùng khi deploy)."""
        import firebase_admin
        from firebase_admin import credentials, firestore

        if not firebase_admin._apps:
            firebase_admin.initialize_app(credentials.Certificate(cred))
        self.db = firestore.client()

    def _dev(self, device_id: str):
        return self.db.collection("devices").document(device_id)

    def get_status(self, device_id: str) -> dict:
        snap = self._dev(device_id).get()
        return (snap.to_dict() or {}) if snap.exists else {}

    def update_status(self, device_id: str, **fields) -> None:
        self._dev(device_id).set(fields, merge=True)

    def add_docs(self, device_id: str, collection: str, docs: list[dict]) -> None:
        assert collection in COLLECTIONS
        col = self._dev(device_id).collection(collection)
        for i in range(0, len(docs), 400):  # giới hạn 500 thao tác / batch
            batch = self.db.batch()
            for d in docs[i : i + 400]:
                batch.set(col.document(), d)
            batch.commit()

    def query(self, device_id: str, collection: str, since: datetime | None = None,
              limit: int | None = None) -> pd.DataFrame:
        from google.cloud.firestore_v1.base_query import FieldFilter

        q = self._dev(device_id).collection(collection)
        if since is not None:
            q = q.where(filter=FieldFilter("ts", ">=", since))
        q = q.order_by("ts")
        if limit:   # lấy `limit` bản ghi MỚI NHẤT (limit_to_last bắt buộc dùng get(), không dùng stream())
            snaps = q.limit_to_last(limit).get()
        else:
            snaps = q.stream()
        rows = []
        for sn in snaps:
            d = sn.to_dict() or {}
            d["_id"] = sn.id
            rows.append(d)
        return _to_frame(rows, None)


@lru_cache(maxsize=1)
def get_store():
    """Ưu tiên: FIREBASE_CREDENTIALS_JSON (nội dung JSON, dùng khi deploy) > file serviceAccountKey.json > LocalStore."""
    raw = os.getenv("FIREBASE_CREDENTIALS_JSON", "").strip()
    if raw:
        return FirestoreStore(json.loads(raw))
    cred = config.FIREBASE_CREDENTIALS
    if cred and Path(cred).exists():
        return FirestoreStore(cred)
    return LocalStore()