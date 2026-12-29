# -*- coding: utf-8 -*-
"""SARFIX — متغیرهای محیطی و تنظیم لاگ، پیش از هر ماژول دیگری.
متغیرها: BOT_TOKEN, OWNER_ID, API_ID, API_HASH, TOKEN_ENCRYPTION_KEY"""
import os, sys, logging
from cryptography.fernet import Fernet

logging.basicConfig(level=logging.INFO, stream=sys.stdout)  # Railway خروجی stderr را «خطا» می‌شمارد
logging.getLogger("httpx").setLevel(logging.WARNING)  # آدرس درخواست‌ها شامل توکن ربات است
BOT_TOKEN = os.environ["BOT_TOKEN"]
OWNER_ID = int(os.environ["OWNER_ID"])
API_ID = int(os.environ["API_ID"])  # MTProto با خود ربات، برای خواندن فایل‌های بزرگ‌تر از سقف Bot API
API_HASH = os.environ["API_HASH"]
KEY = (os.environ.get("TOKEN_ENCRYPTION_KEY") or os.environ.get("TOKENENCRYPTIONKEY") or "").strip()
fernet = Fernet(KEY.encode()) if KEY else None  # توکن ربات‌های فرزند و پشتیبان‌ها
DATA = "/data" if os.path.isdir("/data") else "."
