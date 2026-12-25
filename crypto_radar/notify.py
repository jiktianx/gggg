from __future__ import annotations

import json
import os
import time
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
        delivered = False
        last_error = ""
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                    if body.get("ok"):
                        delivered = True
                        break
                    last_error = f"chat {target}: API returned ok=false"
            except urllib.error.HTTPError as exc:
                try:
                    detail = json.loads(exc.read().decode("utf-8", "replace")).get("description", "")
                except Exception:
                    detail = ""
                last_error = f"chat {target}: HTTP {exc.code} {detail[:120]}"
                # Retry rate-limit and server errors only.
                if exc.code != 429 and exc.code < 500:
                    break
            except (urllib.error.URLError, OSError) as exc:
                last_error = f"chat {target}: {type(exc).__name__}: {exc}"
            if attempt < 2:
                time.sleep(0.7 * (attempt + 1))
        if delivered:
            sent += 1
        else:
            errors.append(last_error or f"chat {target}: failed")
    if sent:
        return True
    raise RuntimeError("Telegram delivery failed: " + "; ".join(errors)[:400])
