from __future__ import annotations

import json
import os
import urllib.error
import urllib.request


def telegram_configured() -> bool:
    return bool((os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TG_BOT_TOKEN")) and (os.environ.get("TELEGRAM_CHAT_ID") or os.environ.get("TG_CHAT_ID")))


def send_telegram(text: str, timeout: float = 20.0) -> bool:
    """Send via Telegram Bot API only when both env vars are configured."""
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TG_BOT_TOKEN") or "").strip()
    chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or os.environ.get("TG_CHAT_ID") or "").strip()
    if not token or not chat_id:
        return False
    # One or more numeric chat ids may be supplied as a comma-separated list.
    targets = [x.strip() for x in chat_id.split(",") if x.strip()]
    sent = 0
    errors: list[str] = []
    for target in targets:
        payload = json.dumps({"chat_id": target, "text": text[:4090], "disable_web_page_preview": True}).encode("utf-8")
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "crypto-radar-cli/1.0"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if body.get("ok"):
                    sent += 1
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8", "replace")).get("description", "")
            except Exception:
                detail = ""
            errors.append(f"chat {target}: HTTP {exc.code} {detail[:120]}")
    if sent:
        return True
    raise RuntimeError("Telegram delivery failed: " + "; ".join(errors)[:400])
