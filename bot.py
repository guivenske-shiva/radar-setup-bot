import json
import os
import feedparser
import requests

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

GEMINI_MODEL = "gemini-3.5-flash-lite"

FEEDS = [
    "https://www.adrenaline.com.br/feed/",
]

KEYWORDS = [
    "mouse", "teclado", "monitor", "ssd", "nvme", "headset",
    "suporte", "webcam", "microfone", "cadeira", "gabinete", "hub",
]

SEEN_FILE = "enviados.json"


def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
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
        "Reescreva este item em até 4 linhas diretas em português, sem exagero, "
        "com no máximo 2 emojis, destacando o benefício ou impacto para quem monta setup. "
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
            seen.add(link)
            sent_count += 1

            if sent_count >= 3:
                break
        if sent_count >= 3:
            break

    save_seen(seen)


if __name__ == "__main__":
    main()
