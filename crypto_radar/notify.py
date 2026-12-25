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
    payload = json.dumps({"chat_id": chat_id, "text": text[:4090], "disable_web_page_preview": True}).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "crypto-radar-cli/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return bool(body.get("ok"))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8", "replace")).get("description", "")
        except Exception:
            detail = ""
        if exc.code == 400:
            # Chat ids are not readable from GitHub Secrets after they are
            # saved. When a newly-created bot reports "chat not found", surface
            # only the private chat ids that have already started this bot so
            # the owner can correct TELEGRAM_CHAT_ID. No message text is read
            # or printed here.
            try:
                with urllib.request.urlopen(
                    f"https://api.telegram.org/bot{token}/getUpdates", timeout=timeout
                ) as upd:
                    updates = json.loads(upd.read().decode("utf-8")).get("result", [])
                chats: dict[int, dict[str, int]] = {}
                for item in updates:
                    message = item.get("message") or item.get("edited_message") or {}
                    chat = message.get("chat", {})
                    if chat.get("type") == "private" and chat.get("id"):
                        cid = int(chat["id"])
                        rec = chats.setdefault(cid, {"messages": 0, "last": 0, "start": 0})
                        rec["messages"] += 1
                        rec["last"] = max(rec["last"], int(message.get("date") or 0))
                        text_value = str(message.get("text") or "")
                        if text_value.startswith("/start"):
                            rec["start"] = max(rec["start"], int(message.get("date") or 0))
                if chats:
                    detail += " | private chats that started this bot: " + ", ".join(
                        f"{cid}(messages={r['messages']},last={r['last']},start={r['start']})"
                        for cid, r in sorted(chats.items(), key=lambda kv: kv[1]["last"], reverse=True)[:5]
                    )
            except Exception:
                pass
        raise RuntimeError(f"Telegram HTTP {exc.code}: {detail[:200]}") from None
