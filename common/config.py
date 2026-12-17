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
MQ_DELTA = float(_env("MQ_DELTA", "400"))            # PHẢI trùng MQ_DELTA trong firmware: mức nền = gas_threshold - MQ_DELTA
FLUSH_COOLDOWN_S = int(_env("FLUSH_COOLDOWN_S", "10"))
FLUSH_ACK_TIMEOUT_S = int(_env("FLUSH_ACK_TIMEOUT_S", "15"))
ALLOW_FLUSH_WHEN_OCCUPIED = _env("ALLOW_FLUSH_WHEN_OCCUPIED", "false").lower() == "true"
OFFLINE_AFTER_S = int(_env("OFFLINE_AFTER_S", "90"))
DETECT_BANNER_S = int(_env("DETECT_BANNER_S", "300"))
DASH_REFRESH_S = int(_env("DASH_REFRESH_S", "5"))
DATA_TTL_S = int(_env("DATA_TTL_S", "30"))      # bao lâu dashboard mới hỏi Firestore lấy bản ghi mới (tiết kiệm lượt đọc)

# MQTT (backend + tools)
MQTT_HOST = _env("MQTT_HOST", "broker.hivemq.com")
MQTT_PORT = int(_env("MQTT_PORT", "1883"))
MQTT_BASE = _env("MQTT_BASE", "toilet")          # phai trung TOPIC_BASE trong firmware

# Telegram (ID 6)
TELEGRAM_TOKEN = _env("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = _env("TELEGRAM_CHAT_ID", "")
TELEGRAM_COOLDOWN_S = int(_env("TELEGRAM_COOLDOWN_S", "300"))   # 5 phut moi loai
LONG_SIT_S = int(_env("LONG_SIT_S", "1200"))                    # ngoi qua 20 phut

# Giu phien su dung chua ghi de gan not so lan xa sau khi roi di
SESSION_HOLD_S = int(_env("SESSION_HOLD_S", "120"))