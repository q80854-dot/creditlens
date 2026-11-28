#!/usr/bin/env python3
"""Show demo accounts to the operator's own terminal on explicit request (never logged).
Prints the current TOTP code for MFA accounts so the demo can be logged into without a phone app."""
import json
import os
import sys
from pathlib import Path

d = Path(os.environ.get("CREDITLENS_SECRETS_DIR", Path(__file__).resolve().parent.parent / "secrets")) / "demo_credentials.json"
if not d.exists():
    sys.exit("尚未建立示範帳號：請先執行 seed（docker compose run --rm seed 或 make seed）")
creds = json.loads(d.read_text())
try:
    import pyotp
except ImportError:  # pragma: no cover
    pyotp = None
print("CreditLens 示範帳號（僅本機合成資料；請勿在其他系統重複使用這些密碼）\n")
for user, c in creds.items():
    print(f"- {user:11s} 角色 {c['role']:17s} 密碼 {c['password']}")
    if c.get("totp_secret"):
        now = pyotp.TOTP(c["totp_secret"]).now() if pyotp else "（需 pyotp）"
        print(f"  {'':11s} MFA 金鑰 {c['totp_secret']}   目前驗證碼 {now}（30 秒更新；可加入驗證器 App）")
print("\n登入網址：http://127.0.0.1:8000/login")
