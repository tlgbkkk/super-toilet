"""Cấu hình, đọc từ biến môi trường / file .env."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _env(name, default):
    return os.getenv(name, default)


DEVICE_ID = _env("DEVICE_ID", "toilet-01")
TZ = _env("TZ_NAME", "Asia/Ho_Chi_Minh")
MOCK_MODE = _env("MOCK_MODE", "true").lower() == "true"

# Dữ liệu: có serviceAccountKey.json thì dùng Firestore, không thì dùng thư mục data/
_cred = _env("FIREBASE_CREDENTIALS", "./serviceAccountKey.json")
FIREBASE_CREDENTIALS = str((ROOT / _cred).resolve()) if _cred else ""
DATA_DIR = ROOT / "data"

# Backend (chỉ dùng khi MOCK_MODE=false)
API_URL = _env("API_URL", "http://localhost:8000")
API_KEY = _env("API_KEY", "")

# Nghiệp vụ
WATER_PER_FLUSH_L = float(_env("WATER_PER_FLUSH_L", "6"))
GAS_THRESHOLD = float(_env("GAS_THRESHOLD", "400"))
FLUSH_COOLDOWN_S = int(_env("FLUSH_COOLDOWN_S", "10"))
FLUSH_ACK_TIMEOUT_S = int(_env("FLUSH_ACK_TIMEOUT_S", "15"))
ALLOW_FLUSH_WHEN_OCCUPIED = _env("ALLOW_FLUSH_WHEN_OCCUPIED", "false").lower() == "true"
OFFLINE_AFTER_S = int(_env("OFFLINE_AFTER_S", "90"))
DETECT_BANNER_S = int(_env("DETECT_BANNER_S", "300"))
DASH_REFRESH_S = int(_env("DASH_REFRESH_S", "5"))
