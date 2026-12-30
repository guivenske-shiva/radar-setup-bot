import html
import json
import os
import re
from datetime import datetime, timezone
import feedparser
import requests

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

BSKY_HANDLE = os.environ.get("BSKY_HANDLE", "").strip()
BSKY_APP_PASSWORD = os.environ.get("BSKY_APP_PASSWORD", "").strip()
SITE_URL = os.environ.get(
    "SITE_URL", "https://guivenske-shiva.github.io/radar-setup-bot/"
).strip()

GEMINI_MODEL = "gemini-3.5-flash-lite"

FEEDS = [
    "https://www.adrenaline.com.br/feed/",
    "https://tecnoblog.net/feed/",
    "https://www.hardware.com.br/feed/",
]

# Palavras de hardware/setup exigidas no TÍTULO (evita jogos falando "suporte a 120 FPS")
KEYWORDS_TITLE = [
    "mouse", "teclado", "monitor", "ssd", "nvme", "headset",
    "suporte", "webcam", "microfone", "cadeira", "gabinete",
    "hub usb", "dock", "placa de vídeo", "placa-mãe", "memória ram",
    "fonte", "cooler", "water cooler", "notebook", "periférico",
]

# Termos de exclusão para barrar jogos, emuladores, consoles e filmes
BLACKLIST = [
    "emulador", "ps3", "ps4", "ps5", "xbox", "nintendo", "switch",
    "jogo", "game", "gameplay", "trailer", "patch", "dlc", "filme",
    "série", "netflix", "steam", "epic games", "killzone", "resident evil",
    "smartphone", "celular", "iphone", "samsung", "xiaomi", "realme", "motorola",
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


def is_relevant_hardware(title):
    t = title.lower()
    if any(b in t for b in BLACKLIST):
        return False
    return any(k in t for k in KEYWORDS_TITLE)


def clean_plain_text(text):
    # Remove links em Markdown [texto](url) -> texto
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1", text or "")
    # Remove negrito/itálico soltos e quebras excessivas
    text = text.replace("**", "").replace("__", "")
    return " ".join(text.split()).strip()


def fit_bluesky_text(copy, title, url, limit=300):
    suffix = f"\n\n{url}"
    avail = limit - len(suffix)
    clean = clean_plain_text(copy)

    # Trava contra resposta curta/quebrada da IA (ex.: "Su")
    if len(clean) < 25:
        clean = clean_plain_text(title)

    if len(clean) <= avail:
        return f"{clean}{suffix}"

    cut = clean[: max(0, avail - 1)].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{cut}…{suffix}"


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
        "Reescreva este item em até 2 linhas diretas em português (máximo 200 caracteres), "
        "sem exagero, sem usar links ou Markdown, com no máximo 2 emojis, destacando o benefício "
        "para quem monta setup. Finalize sempre a frase de forma completa.\n\n"
        f"Título: {title}\nLink origem: {link}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "maxOutputTokens": 250,
            "temperature": 0.6,
        },
    }
    r = requests.post(url, headers=headers, json=payload, timeout=30)
    if not r.ok:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    data = r.json()
    text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
    return clean_plain_text(text)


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

    display_copy = clean_plain_text(copy)
    if len(display_copy) < 25:
        display_copy = title

    safe_title = html.escape(title)
    safe_copy = html.escape(display_copy)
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


def post_bluesky(copy, title, fallback_link):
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
    text = fit_bluesky_text(copy, title, target_link, limit=300)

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
        for entry in parsed.entries[:20]:
            link = entry.get("link", "").strip()
            title = entry.get("title", "").strip()
            if not link or link in seen:
                continue

            if not is_relevant_hardware(title):
                continue

            try:
                copy = summarize_with_gemini(title, link)
            except Exception as e:
                print(f"Fallback Gemini em '{title}': {e}")
                copy = title

            msg = (
                "RASCUNHO SETUP (validar afiliado antes de encaminhar)\n\n"
                f"{copy}\n\n"
                f"Fonte: {link}"
            )
            send_telegram(msg)
            update_site(title, copy, link)
            try:
                post_bluesky(copy, title, link)
            except Exception as e:
                send_telegram(f"⚠️ Falha ao postar no Bluesky: {e}")

            seen.add(link)
            sent_count += 1

            if sent_count >= 2:
                break
        if sent_count >= 2:
            break

    save_seen(seen)
    print(f"Finalizado. Novos itens processados: {sent_count}")


if __name__ == "__main__":
    main()
