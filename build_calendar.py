import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import requests
from hijridate import Hijri, Gregorian
from icalendar import Calendar, Event

# Load central configuration
CONFIG_PATH = Path(__file__).parent / "config.json"
with open(CONFIG_PATH, "r", encoding="utf-8") as cfg_file:
    CONFIG = json.load(cfg_file)

API_URL = "https://en.wikishia.net/w/api.php"
HEADERS = {"User-Agent": "WikiShiaCalendarBot/1.0 (Personal ICS Generator)"}
HIJRI_OFFSET_DAYS = int(CONFIG.get("hijri_offset_days", 0))
INCLUDE_GREGORIAN_EVENTS = bool(CONFIG.get("include_gregorian_events", True))
CALENDAR_NAME = CONFIG.get("calendar_name", "WikiShia All Events")
OUTPUT_FILE = CONFIG.get("output_file", "wikishia.ics")

GREGORIAN_MONTHS = [
    ("January", 31), ("February", 29), ("March", 31), ("April", 30),
    ("May", 31), ("June", 30), ("July", 31), ("August", 31),
    ("September", 30), ("October", 31), ("November", 30), ("December", 31),
]

HIJRI_MONTHS = [
    "Muharram", "Safar", "Rabi' I", "Rabi' II",
    "Jumada I", "Jumada II", "Rajab", "Sha'ban",
    "Ramadan", "Shawwal", "Dhu l-Qa'da", "Dhu l-Hijja",
]


def clean_wikitext(text: str) -> str:
    """Strip MediaWiki links, formatting, references, HTML tags, and templates."""
    text = re.sub(r"<ref[^>]*>.*?</ref>", "", text, flags=re.DOTALL)
    text = re.sub(r"<ref[^>]*/>", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", text)
    text = text.replace("'''", "").replace("''", "")
    return re.sub(r"\s+", " ", text).strip()


def extract_events(wikitext: str) -> list[str]:
    """Extract hyphenated, bulleted, or year-prefixed event lines from a day page."""
    events = []
    for line in wikitext.splitlines():
        stripped = line.strip()
        if not stripped:
            continue

        # Remove <noinclude> wrappers if inline
        stripped = re.sub(r"</?noinclude>", "", stripped).strip()
        if not stripped:
            continue

        # Skip templates, categories, tables, headers, and files
        if stripped.startswith(("[[Category:", "{{", "{|", "|", "!", "==", "[[File:", "[[Image:")):
            continue

        is_list_item = bool(re.match(r"^[-*•–—]\s+", stripped))
        is_year_line = bool(re.match(r"^(\[\[)?\d{1,4}\s*(AH|CE|BC|BCE)", stripped, re.IGNORECASE))

        if is_list_item or is_year_line:
            raw_text = re.sub(r"^[-*•–—]\s*", "", stripped)
            cleaned = clean_wikitext(raw_text)
            if "day of the year in the conventional" in cleaned.lower():
                continue
            if len(cleaned) > 8 and not cleaned.lower().startswith("category:"):
                events.append(cleaned)

    return events


def fetch_pages_in_batches(titles: list[str], batch_size: int = 50) -> dict[str, str]:
    """Query MediaWiki API in batches and return {title: wikitext}."""
    results = {}
    for i in range(0, len(titles), batch_size):
        batch = titles[i : i + batch_size]
        params = {
            "action": "query",
            "prop": "revisions",
            "rvprop": "content",
            "rvslots": "main",
            "titles": "|".join(batch),
            "format": "json",
            "formatversion": "2",
        }
        resp = requests.get(API_URL, params=params, headers=HEADERS, timeout=30)
        resp.raise_for_status()
        data = resp.json()

        for page in data.get("query", {}).get("pages", []):
            if page.get("missing"):
                continue
            revs = page.get("revisions", [])
            if revs:
                content = revs[0].get("slots", {}).get("main", {}).get("content", "")
                results[page["title"]] = content
    return results


def create_ics_event(summary: str, event_date: date, source_label: str) -> Event:
    """Create a deterministic, RFC 5545 compliant all-day VEVENT."""
    ev = Event()
    uid_hash = hashlib.md5(f"{event_date.isoformat()}-{summary}".encode("utf-8")).hexdigest()
    ev.add("uid", f"{uid_hash}@wikishia-ics")
    ev.add("dtstamp", datetime.now(timezone.utc))
    ev.add("summary", summary)
    ev.add("dtstart", event_date)
    ev.add("dtend", event_date + timedelta(days=1))
    ev.add(
        "description",
        f"Source: WikiShia ({source_label})\nhttps://en.wikishia.net/view/{source_label.replace(' ', '_')}",
    )
    return ev


def main():
    today = date.today()
    window_start = today - timedelta(days=7)
    window_end = today + timedelta(days=180)  # Adjust to 365 if total events stay under ~900

    current_greg_years = [today.year, today.year + 1]
    current_hijri_year = Gregorian(today.year, today.month, today.day).to_hijri().year
    hijri_years = [current_hijri_year, current_hijri_year + 1]

    collected_events = []  # List of tuples: (target_date, summary, source_label)

    # 1. Fetch and process Hijri day pages
    hijri_titles = [f"{month} {day}" for month in HIJRI_MONTHS for day in range(1, 31)]
    hijri_pages = fetch_pages_in_batches(hijri_titles)

    for month_idx, month_name in enumerate(HIJRI_MONTHS, start=1):
        for day in range(1, 31):
            title = f"{month_name} {day}"
            wikitext = hijri_pages.get(title)
            if not wikitext:
                continue
            events = extract_events(wikitext)
            for h_year in hijri_years:
                try:
                    g_date = Hijri(h_year, month_idx, day).to_gregorian()
                    target_date = date(g_date.year, g_date.month, g_date.day) + timedelta(days=HIJRI_OFFSET_DAYS)
                except ValueError:
                    continue
                if window_start <= target_date <= window_end:
                    for ev_text in events:
                        collected_events.append((target_date, f"[{day} {month_name}] {ev_text}", title))

    # 2. Fetch and process Gregorian day pages
    if INCLUDE_GREGORIAN_EVENTS:
        greg_titles = [f"{month} {day}" for month, max_d in GREGORIAN_MONTHS for day in range(1, max_d + 1)]
        greg_pages = fetch_pages_in_batches(greg_titles)

        for month_idx, (month_name, max_d) in enumerate(GREGORIAN_MONTHS, start=1):
            for day in range(1, max_d + 1):
                title = f"{month_name} {day}"
                wikitext = greg_pages.get(title)
                if not wikitext:
                    continue
                events = extract_events(wikitext)
                for g_year in current_greg_years:
                    try:
                        target_date = date(g_year, month_idx, day)
                    except ValueError:
                        continue
                    if window_start <= target_date <= window_end:
                        for ev_text in events:
                            collected_events.append((target_date, f"[Gregorian] {ev_text}", title))

    # 3. Sort chronologically so nearest events are always at the top of the ICS file
    collected_events.sort(key=lambda item: item[0])

    cal = Calendar()
    cal.add("prodid", "-//WikiShia Comprehensive Calendar//EN")
    cal.add("version", "2.0")
    cal.add("calscale", "GREGORIAN")
    cal.add("method", "PUBLISH")
    cal.add("x-wr-calname", CALENDAR_NAME)
    cal.add("x-wr-caldesc", f"Auto-updating WikiShia calendar (Hijri offset: {HIJRI_OFFSET_DAYS:+d} days).")

    for target_date, summary, title in collected_events:
        cal.add_component(create_ics_event(summary, target_date, title))

    with open(OUTPUT_FILE, "wb") as f:
        f.write(cal.to_ical())

    print(f"Generated {OUTPUT_FILE}")
    print(f"Window: {window_start.isoformat()} to {window_end.isoformat()}")
    print(f"Total events: {len(collected_events)}")

if __name__ == "__main__":
    main()