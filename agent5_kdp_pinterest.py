import json
import os
import re
import textwrap
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from html import escape
from pathlib import Path

import httpx
from google import genai
from google.genai import types
from PIL import Image, ImageDraw, ImageFont

SITE_URL = "https://smayannitnaware05-cmyk.github.io"
PINTEREST_VERIFY = "d8516ca8c6905efaf169b44ef2ba9819"

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
HQ_GROUP_ID = os.getenv("HQ_GROUP_ID", "-1005887634814").strip()
MARKETING_TOPIC_ID = int(os.getenv("MARKETING_TOPIC_ID", "3"))

ROOT = Path(__file__).parent
BOOKS_PATH = ROOT / "books.json"
RSS_PATH = ROOT / "rss.xml"
PINS_DIR = ROOT / "pins"
IMG_DIR = PINS_DIR / "img"
HISTORY_PATH = PINS_DIR / "pin_history.json"
PINS_DIR.mkdir(parents=True, exist_ok=True)
IMG_DIR.mkdir(parents=True, exist_ok=True)

PALETTES = [
    {"bg": "#0F172A", "card": "#1E293B", "accent": "#F59E0B", "text": "#F8FAFC", "muted": "#CBD5E1", "cta_text": "#0F172A"},
    {"bg": "#1B2A2F", "card": "#263B42", "accent": "#FBBF24", "text": "#FEF9EF", "muted": "#D1E2E6", "cta_text": "#1B2A2F"},
    {"bg": "#2B1D34", "card": "#3D2A4A", "accent": "#F472B6", "text": "#FDF2F8", "muted": "#E9D5FF", "cta_text": "#2B1D34"},
    {"bg": "#1E293B", "card": "#334155", "accent": "#38BDF8", "text": "#F8FAFC", "muted": "#CBD5E1", "cta_text": "#0F172A"},
    {"bg": "#2C1E18", "card": "#422E25", "accent": "#FB923C", "text": "#FFF7ED", "muted": "#FED7AA", "cta_text": "#2C1E18"},
    {"bg": "#132A13", "card": "#1E3F20", "accent": "#FACC15", "text": "#F7FEE7", "muted": "#D9F99D", "cta_text": "#132A13"},
]

ANGLES = [
    "cozy weekend gift idea",
    "screen-free creative break",
    "calm stress-relief hobby",
    "thoughtful birthday or holiday gift",
    "curated collector edition highlight",
    "quick peek inside the pages",
    "parent-approved quiet time pick",
    "minimalist aesthetic bookshelf pick",
]


def load_pinned_asins() -> tuple[list, set[str]]:
    """Load already-pinned ASINs from pin_history.json AND existing pins/*.html files."""
    history_entries: list = []
    pinned: set[str] = set()

    if HISTORY_PATH.exists():
        try:
            raw = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                history_entries = raw
                for item in raw:
                    if isinstance(item, dict) and item.get("asin"):
                        pinned.add(str(item["asin"]).strip().upper())
                    elif isinstance(item, str):
                        pinned.add(item.strip().upper())
            elif isinstance(raw, dict):
                for key in ("pinned_asins", "history", "pins"):
                    vals = raw.get(key)
                    if isinstance(vals, list):
                        for item in vals:
                            if isinstance(item, dict) and item.get("asin"):
                                pinned.add(str(item["asin"]).strip().upper())
                                history_entries.append(item)
                            elif isinstance(item, str):
                                pinned.add(item.strip().upper())
                                history_entries.append({"asin": item.strip().upper()})
        except Exception as exc:
            print(f"Warning reading pin_history.json: {exc}")

    # Also scan existing pin HTML filenames (e.g., pin-20261224-1000-b0hxmb36xy.html)
    for html_file in PINS_DIR.glob("*.html"):
        m = re.search(r"(b0[a-z0-9]{8})", html_file.stem.lower())
        if m:
            pinned.add(m.group(1).upper())

    return history_entries, pinned


def save_pin_history(history_entries: list, asin: str, title: str, page_url: str, angle: str):
    history_entries.append({
        "asin": asin.upper(),
        "title": title,
        "page_url": page_url,
        "angle": angle,
        "published_at": datetime.now(timezone.utc).isoformat(),
    })
    HISTORY_PATH.write_text(json.dumps(history_entries, indent=2), encoding="utf-8")


def load_font(size: int, bold: bool = True):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def render_pin_image(out_path: Path, badge: str, headline: str, subline: str, price: str, palette: dict):
    W, H = 1000, 1500
    img = Image.new("RGB", (W, H), palette["bg"])
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([40, 40, W - 40, H - 40], radius=48, outline=palette["accent"], width=6)
    draw.rounded_rectangle([90, 120, W - 90, H - 120], radius=36, fill=palette["card"])

    badge_font = load_font(28, bold=True)
    badge_text = badge.upper()[:34]
    bbox = draw.textbbox((0, 0), badge_text, font=badge_font)
    bw, bh = bbox[2] - bbox[0], bbox[3] - bbox[1]
    px = (W - bw) // 2
    draw.rounded_rectangle([px - 36, 185, px + bw + 36, 185 + bh + 34], radius=30, fill=palette["accent"])
    draw.text((px, 198), badge_text, font=badge_font, fill=palette["cta_text"])

    title_font = load_font(74, bold=True)
    y = 330
    for line in textwrap.wrap(headline, width=16)[:4]:
        lb = draw.textbbox((0, 0), line, font=title_font)
        draw.text(((W - (lb[2] - lb[0])) // 2, y), line, font=title_font, fill=palette["text"])
        y += 94

    y += 30
    draw.rounded_rectangle([W // 2 - 120, y, W // 2 + 120, y + 8], radius=4, fill=palette["accent"])
    y += 65

    sub_font = load_font(38, bold=False)
    for line in textwrap.wrap(subline, width=30)[:4]:
        lb = draw.textbbox((0, 0), line, font=sub_font)
        draw.text(((W - (lb[2] - lb[0])) // 2, y), line, font=sub_font, fill=palette["muted"])
        y += 54

    cta_font = load_font(40, bold=True)
    cta_text = f"AVAILABLE ON AMAZON • {price}"
    cb = draw.textbbox((0, 0), cta_text, font=cta_font)
    cw, ch = cb[2] - cb[0], cb[3] - cb[1]
    btn_y = H - 320
    draw.rounded_rectangle([150, btn_y, W - 150, btn_y + ch + 56], radius=44, fill=palette["accent"])
    draw.text(((W - cw) // 2, btn_y + 24), cta_text, font=cta_font, fill=palette["cta_text"])

    foot_font = load_font(30, bold=False)
    foot = "Smayan Books  •  Tap to View on Amazon"
    fb = draw.textbbox((0, 0), foot, font=foot_font)
    draw.text(((W - (fb[2] - fb[0])) // 2, H - 190), foot, font=foot_font, fill=palette["muted"])

    img.save(out_path, format="PNG", optimize=True)


def generate_pin_copy(book: dict, angle: str) -> dict:
    short_title = book.get("short_title") or book.get("title", "Amazon KDP Book")[:45]
    audience = book.get("audience") or "Readers & Gift Seekers"
    summary = book.get("summary") or f"Discover {book.get('title', short_title)} on Amazon."

    fallback = {
        "pin_headline": short_title,
        "pin_subline": audience,
        "seo_title": book.get("title", short_title)[:95],
        "seo_description": f"{summary} Available now on Amazon.",
    }
    if not GEMINI_API_KEY:
        return fallback

    prompt = f"""You are Agent 5 (Pinterest SEO Specialist for Amazon KDP books).
Book:
- Title: {book.get('title', short_title)}
- Short Title: {short_title}
- Audience: {audience}
- Summary: {summary}
- Creative Angle: {angle}

Return ONLY valid JSON with 4 string keys (no URLs, no hashtags, no spammy ALL CAPS):
{{
  "pin_headline": "Short punchy headline for the Pin image (max 5 words)",
  "pin_subline": "Short benefit subtitle for the Pin image (max 10 words)",
  "seo_title": "Natural Pinterest search-optimized Pin title under 90 characters",
  "seo_description": "Helpful 2-3 sentence Pinterest description under 380 characters using natural search keywords, ending with a calm call to view on Amazon"
}}"""

    client = genai.Client(api_key=GEMINI_API_KEY)
    for attempt in range(3):
        try:
            resp = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.7),
            )
            parsed = json.loads((resp.text or "{}").strip())
            if isinstance(parsed, dict) and parsed.get("seo_title"):
                return parsed
        except Exception as exc:
            print(f"Gemini attempt {attempt + 1} failed: {exc}")
            time.sleep(2 * (attempt + 1))

    return fallback


def build_pin_html(title: str, description: str, img_rel: str, amazon_url: str, price: str) -> str:
    t_esc, d_esc = escape(title), escape(description)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="p:domain_verify" content="{PINTEREST_VERIFY}"/>
  <title>{t_esc} | Smayan Books</title>
  <meta name="description" content="{d_esc}" />
  <style>
    body {{ margin:0; font-family: system-ui, -apple-system, sans-serif; background:#0f172a; color:#f8fafc; display:flex; justify-content:center; padding:32px 16px; }}
    .card {{ max-width:560px; width:100%; background:#1e293b; border-radius:20px; padding:28px; box-shadow:0 20px 50px rgba(0,0,0,0.4); text-align:center; }}
    img {{ width:100%; max-width:360px; border-radius:14px; margin-bottom:20px; }}
    h1 {{ font-size:1.5rem; margin:0 0 12px; color:#f8fafc; }}
    p {{ color:#cbd5e1; line-height:1.6; margin:0 0 24px; }}
    .btn {{ display:inline-block; background:#f59e0b; color:#0f172a; font-weight:800; text-decoration:none; padding:16px 32px; border-radius:999px; font-size:1.05rem; }}
    .btn:hover {{ background:#fbbf24; }}
    .back {{ display:block; margin-top:20px; color:#94a3b8; font-size:0.9rem; text-decoration:none; }}
  </style>
</head>
<body>
  <div class="card">
    <img src="../{img_rel}" alt="{t_esc}" />
    <h1>{t_esc}</h1>
    <p>{d_esc}</p>
    <a class="btn" href="{amazon_url}" target="_blank" rel="noopener">Get This Book on Amazon ({price}) &rarr;</a>
    <a class="back" href="../index.html">&larr; Browse All Books by Smayan</a>
  </div>
</body>
</html>
"""


def append_to_rss(title: str, desc: str, page_url: str, img_url: str):
    now_rfc = format_datetime(datetime.now(timezone.utc))
    new_item = f"""    <item>
      <title>{escape(title)}</title>
      <link>{page_url}</link>
      <guid isPermaLink="true">{page_url}</guid>
      <description>{escape(desc)}</description>
      <pubDate>{now_rfc}</pubDate>
      <enclosure url="{img_url}" type="image/png" />
      <media:content url="{img_url}" medium="image" type="image/png" width="1000" height="1500" />
    </item>"""
    xml_text = RSS_PATH.read_text(encoding="utf-8")
    if page_url in xml_text:
        print("Pin already in rss.xml; skipping duplicate.")
        return
    marker = "<language>en-us</language>"
    if marker in xml_text:
        xml_text = xml_text.replace(marker, f"{marker}\n{new_item}", 1)
    RSS_PATH.write_text(xml_text, encoding="utf-8")
    ET.fromstring(xml_text)


def notify_telegram(msg: str):
    if not BOT_TOKEN or not HQ_GROUP_ID:
        return
    try:
        httpx.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={"chat_id": HQ_GROUP_ID, "message_thread_id": MARKETING_TOPIC_ID, "text": msg, "disable_web_page_preview": True},
            timeout=15,
        )
    except Exception:
        pass


def main():
    books = [b for b in json.loads(BOOKS_PATH.read_text(encoding="utf-8")) if b.get("enabled")]
    if not books:
        print("No enabled books in books.json.")
        return

    history_entries, pinned_asins = load_pinned_asins()

    # STRICT NO-REPEAT RULE: Only pick books whose ASIN has NEVER been pinned before.
    unpinned_books = [
        b for b in books
        if str(b.get("asin", "")).strip().upper() not in pinned_asins
    ]
    if not unpinned_books:
        print("All enabled KDP books have already been published once on Pinterest. Exiting cleanly (strict no-repeat).")
        return

    book = unpinned_books[0]
    asin = str(book["asin"]).strip().upper()
    short_title = book.get("short_title") or book.get("title", asin)[:45]
    amazon_url = book.get("url") or f"https://www.amazon.com/dp/{asin}"
    price = book.get("price", "$9.99")

    idx = len(history_entries)
    palette = PALETTES[idx % len(PALETTES)]
    angle = ANGLES[idx % len(ANGLES)]

    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%d-%H%M")
    slug = f"pin-{stamp}-{asin.lower()}"

    copy = generate_pin_copy(book, angle)
    img_rel = f"pins/img/{slug}.png"
    page_rel = f"pins/{slug}.html"

    render_pin_image(
        ROOT / img_rel,
        badge=book.get("badge", "AMAZON KDP BOOK"),
        headline=copy.get("pin_headline", short_title),
        subline=copy.get("pin_subline", book.get("audience", "Available on Amazon")),
        price=price,
        palette=palette,
    )

    seo_title = copy.get("seo_title", book.get("title", short_title))[:95]
    seo_desc = copy.get("seo_description", book.get("summary", ""))[:450]
    (ROOT / page_rel).write_text(
        build_pin_html(seo_title, seo_desc, img_rel, amazon_url, price),
        encoding="utf-8",
    )

    page_url = f"{SITE_URL}/{page_rel}"
    img_url = f"{SITE_URL}/{img_rel}"
    append_to_rss(seo_title, seo_desc, page_url, img_url)
    save_pin_history(history_entries, asin, short_title, page_url, angle)

    remaining = len(unpinned_books) - 1
    notify_telegram(
        f"AGENT 5 (KDP PINTEREST AUTO-PUBLISH — STRICT 1x/BOOK)\n"
        f"New fresh Pin added to RSS feed!\n\n"
        f"Book: {short_title} ({asin})\n"
        f"Pin Title: {seo_title}\n"
        f"Page: {page_url}\n"
        f"Remaining unpinned books in queue: {remaining}\n"
        f"Pinterest will auto-publish this Pin within 24 hours."
    )
    print(f"Published fresh KDP Pin ({asin}): {page_url} | Remaining unpinned: {remaining}")


if __name__ == "__main__":
    main()
