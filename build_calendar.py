import hashlib
import json
import re
from datetime import date, timedelta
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
    """Strip MediaWiki links, formatting, references, and templates."""
    text = re.sub(r"<ref[^>]*>.*?</ref>", "", text, flags=re.DOTALL)
    text = re.sub(r"<ref[^>]*/>", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", text)
    text = text.replace("'''", "").replace("''", "")
    return re.sub(r"\s+", " ", text).strip()


def parse_hijri_month_page(wikitext: str) -> dict[int, list[str]]:
    """Parse 'Historical Anniversaries of <Month>' into {day: [events]}."""
    day_events: dict[int, list[str]] = {}
    current_day: int | None = None

    for line in wikitext.splitlines():
        stripped = line.strip()
        if not stripped:
            continue

        # Detect section headers like '== Jumada II 18 ==' or '=== Rajab 1 ==='
        header_match = re.match(r"^=+\s*(.*?)\s*=+$", stripped)
        if header_match:
            header_text = header_match.group(1)
            day_match = re.search(r"(\d{1,2})\s*$", header_text)
            if day_match and not any(
                skip in header_text.lower()
                for skip in ("external", "note", "reference", "see also")
            ):
                current_day = int(day_match.group(1))
                day_events.setdefault(current_day, [])
            else:
                current_day = None
            continue

        if current_day is None:
            continue

        # Skip wiki categories, templates, tables, and image embeds
        if stripped.startswith(("[[Category:", "{{", "{|", "|", "!", "[[File:", "[[Image:")):
            continue

        cleaned = clean_wikitext(stripped.lstrip("*#:").strip())
        if len(cleaned) > 8:
            day_events[current_day].append(cleaned)

    return day_events


def extract_gregorian_events(wikitext: str) -> list[str]:
    """Extract bulleted or year-prefixed event lines from Gregorian day pages."""
    events = []
    for line in wikitext.splitlines():
        stripped = line.strip()
        if stripped.startswith(("[[Category:", "{{", "{|", "|", "!", "==")):
            continue
        is_bullet = stripped.startswith("*") and not stripped.startswith("**")
        is_year_line = bool(re.match(r"^\d{3,4}\s*(CE|BC|BCE)?\s*[-–—]", stripped))
        if is_bullet or is_year_line:
            cleaned = clean_wikitext(stripped.lstrip("*").strip())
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


def create_ics_event(summary: str, event_date: date, source_label: str, page_title: str) -> Event:
    """Create a deterministic all-day VEVENT."""
    ev = Event()
    uid_hash = hashlib.md5(f"{event_date.isoformat()}-{summary}".encode("utf-8")).hexdigest()
    ev.add("uid", f"{uid_hash}@wikishia-ics")
    ev.add("summary", summary)
    ev.add("dtstart", event_date)
    ev.add("dtend", event_date + timedelta(days=1))
    ev.add(
        "description",
        f"Source: WikiShia ({source_label})\nhttps://en.wikishia.net/view/{page_title.replace(' ', '_')}",
    )
    return ev


def main():
    today = date.today()
    current_greg_years = [today.year, today.year + 1]
    current_hijri_year = Gregorian(today.year, today.month, today.day).to_hijri().year
    hijri_years = [current_hijri_year, current_hijri_year + 1]

    cal = Calendar()
    cal.add("prodid", "-//WikiShia Comprehensive Calendar//EN")
    cal.add("version", "2.0")
    cal.add("x-wr-calname", CALENDAR_NAME)
    cal.add("x-wr-caldesc", f"Auto-updating WikiShia calendar (Hijri offset: {HIJRI_OFFSET_DAYS:+d} days).")

    total_events = 0

    # 1. Fetch and process the 12 consolidated Hijri monthly pages
    hijri_page_titles = [f"Historical Anniversaries of {month}" for month in HIJRI_MONTHS]
    hijri_pages = fetch_pages_in_batches(hijri_page_titles)

    for month_idx, month_name in enumerate(HIJRI_MONTHS, start=1):
        page_title = f"Historical Anniversaries of {month_name}"
        wikitext = hijri_pages.get(page_title)
        if not wikitext:
            continue
        parsed_days = parse_hijri_month_page(wikitext)
        for day, events in parsed_days.items():
            for h_year in hijri_years:
                try:
                    g_date = Hijri(h_year, month_idx, day).to_gregorian()
                    target_date = date(g_date.year, g_date.month, g_date.day) + timedelta(days=HIJRI_OFFSET_DAYS)
                except ValueError:
                    continue
                for ev_text in events:
                    cal.add_component(
                        create_ics_event(f"[{day} {month_name}] {ev_text}", target_date, f"{day} {month_name}", page_title)
                    )
                    total_events += 1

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
                events = extract_gregorian_events(wikitext)
                for g_year in current_greg_years:
                    try:
                        target_date = date(g_year, month_idx, day)
                    except ValueError:
                        continue
                    for ev_text in events:
                        cal.add_component(
                            create_ics_event(f"[Gregorian] {ev_text}", target_date, title, title)
                        )
                        total_events += 1

    with open(OUTPUT_FILE, "wb") as f:
        f.write(cal.to_ical())
    print(f"Generated {OUTPUT_FILE} with {total_events} total events (hijri_offset_days={HIJRI_OFFSET_DAYS})")


if __name__ == "__main__":
    main()