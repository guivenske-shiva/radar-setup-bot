import html
import json
import os
from datetime import datetime, timezone
import feedparser
import requests

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

BSKY_HANDLE = os.environ.get("BSKY_HANDLE", "").strip()
BSKY_APP_PASSWORD = os.environ.get("BSKY_APP_PASSWORD", "").strip()
SITE_URL = os.environ.get("SITE_URL", "https://guivenske-shiva.github.io/radar-setup-bot/").strip()

GEMINI_MODEL = "gemini-3.5-flash-lite"

FEEDS = [
    "https://www.adrenaline.com.br/feed/",
]

KEYWORDS = [
    "mouse", "teclado", "monitor", "ssd", "nvme", "headset",
    "suporte", "webcam", "microfone", "cadeira", "gabinete", "hub",
]

SEEN_FILE = "enviados.json"
SITE_FILE = "docs/index.html"
SITE_MARKER = "<!-- AUTO_POSTS -->"


def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            try:
                data = json.load(f)
                if isinstance(data, list):
                    return set(data)
            except json.JSONDecodeError:
                pass
    return set()


def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(list(seen))[-500:], f, ensure_ascii=False, indent=2)


def summarize_with_gemini(title, link):
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent"
    )
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": GEMINI_API_KEY,
    }
    prompt = (
        "Você é um curador de ofertas e novidades de Setup, Home Office e PC. "
        "Reescreva este item em até 3 linhas diretas em português (máximo 220 caracteres), "
        "sem exagero, com no máximo 2 emojis, destacando o benefício ou impacto para quem monta setup. "
        "Finalize sempre a última frase de forma completa.\n\n"
        f"Título: {title}\nLink origem: {link}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "maxOutputTokens": 300,
            "temperature": 0.7,
        },
    }
    r = requests.post(url, headers=headers, json=payload, timeout=30)
    if not r.ok:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    data = r.json()
    return data["candidates"][0]["content"]["parts"][0]["text"].strip()


def send_telegram(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "disable_web_page_preview": False,
    }
    r = requests.post(url, json=payload, timeout=30)
    r.raise_for_status()


def update_site(title, copy, link):
    if not os.path.exists(SITE_FILE):
        return
    with open(SITE_FILE, "r", encoding="utf-8") as f:
        content = f.read()
    if SITE_MARKER not in content:
        return

    safe_title = html.escape(title)
    safe_copy = html.escape(copy)
    safe_link = html.escape(link, quote=True)
    card_html = (
        f"{SITE_MARKER}\n"
        f'        <div class="feed-item">\n'
        f"          <strong>{safe_title}</strong>\n"
        f"          <p>{safe_copy}</p>\n"
        f'          <a href="{safe_link}" target="_blank" rel="noopener">Ver fonte completa</a>\n'
        f"        </div>"
    )
    updated = content.replace(SITE_MARKER, card_html, 1)
    with open(SITE_FILE, "w", encoding="utf-8") as f:
        f.write(updated)


def post_bluesky(copy, fallback_link):
    if not BSKY_HANDLE or not BSKY_APP_PASSWORD:
        return

    session_url = "https://bsky.social/xrpc/com.atproto.server.createSession"
    s = requests.post(
        session_url,
        json={"identifier": BSKY_HANDLE, "password": BSKY_APP_PASSWORD},
        timeout=30,
    )
    s.raise_for_status()
    session = s.json()
    access_jwt = session["accessJwt"]
    did = session["did"]

    target_link = SITE_URL if SITE_URL else fallback_link
    suffix = f"\n\n{target_link}"
    text = f"{copy}{suffix}"
    if len(text) > 300:
        max_copy = max(0, 300 - len(suffix) - 3)
        text = f"{copy[:max_copy]}...{suffix}"

    record_url = "https://bsky.social/xrpc/com.atproto.repo.createRecord"
    payload = {
        "repo": did,
        "collection": "app.bsky.feed.post",
        "record": {
            "$type": "app.bsky.feed.post",
            "text": text,
            "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        },
    }
    r = requests.post(
        record_url,
        headers={"Authorization": f"Bearer {access_jwt}"},
        json=payload,
        timeout=30,
    )
    r.raise_for_status()


def main():
    seen = load_seen()
    sent_count = 0

    for feed_url in FEEDS:
        parsed = feedparser.parse(feed_url)
        for entry in parsed.entries[:15]:
            link = entry.get("link", "").strip()
            title = entry.get("title", "").strip()
            if not link or link in seen:
                continue

            haystack = f"{title} {entry.get('summary', '')}".lower()
            if not any(k in haystack for k in KEYWORDS):
                continue

            try:
                copy = summarize_with_gemini(title, link)
            except Exception as e:
                copy = f"{title}\n(Fallback sem IA: {e})"

            msg = (
                "RASCUNHO SETUP (validar afiliado antes de encaminhar)\n\n"
                f"{copy}\n\n"
                f"Fonte: {link}"
            )
            send_telegram(msg)
            update_site(title, copy, link)
            try:
                post_bluesky(copy, link)
            except Exception as e:
                send_telegram(f"⚠️ Falha ao postar no Bluesky: {e}")

            seen.add(link)
            sent_count += 1

            if sent_count >= 3:
                break
        if sent_count >= 3:
            break

    save_seen(seen)


if __name__ == "__main__":
    main()
