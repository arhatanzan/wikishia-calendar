import hashlib
import re
from datetime import date, timedelta
import requests
from hijridate import Hijri, Gregorian
from icalendar import Calendar, Event

# Configuration
API_URL = "https://en.wikishia.net/w/api.php"
HEADERS = {"User-Agent": "WikiShiaCalendarBot/1.0 (Personal ICS Generator)"}
HIJRI_OFFSET_DAYS = 0  # Set to +1 or -1 if local moonsighting differs from Umm al-Qura
INCLUDE_GREGORIAN_EVENTS = True  # Set to False to include only Hijri-anchored events
OUTPUT_FILE = "wikishia.ics"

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
    # Remove <ref>...</ref> and self-closing <ref .../>
    text = re.sub(r"<ref[^>]*>.*?</ref>", "", text, flags=re.DOTALL)
    text = re.sub(r"<ref[^>]*/>", "", text)
    # Remove HTML tags
    text = re.sub(r"<[^>]+>", "", text)
    # Remove templates {{...}}
    text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    # Convert [[Target|Display]] -> Display, and [[Target]] -> Target
    text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", text)
    # Remove bold/italic quotes
    text = text.replace("'''", "").replace("''", "")
    # Collapse whitespace
    return re.sub(r"\s+", " ", text).strip()


def extract_events(wikitext: str) -> list[str]:
    """Extract bulleted event lines from a WikiShia day page."""
    events = []
    for line in wikitext.splitlines():
        stripped = line.strip()
        if stripped.startswith("*") and not stripped.startswith("**"):
            cleaned = clean_wikitext(stripped.lstrip("*").strip())
            # Filter out navigation/category/empty artifacts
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
    """Create a deterministic all-day VEVENT."""
    ev = Event()
    uid_hash = hashlib.md5(f"{event_date.isoformat()}-{summary}".encode("utf-8")).hexdigest()
    ev.add("uid", f"{uid_hash}@wikishia-ics")
    ev.add("summary", summary)
    ev.add("dtstart", event_date)
    ev.add("dtend", event_date + timedelta(days=1))
    ev.add("description", f"Source: WikiShia ({source_label})\nhttps://en.wikishia.net/view/{source_label.replace(' ', '_')}")
    return ev


def main():
    today = date.today()
    current_greg_years = [today.year, today.year + 1]
    current_hijri_year = Gregorian(today.year, today.month, today.day).to_hijri().year
    hijri_years = [current_hijri_year, current_hijri_year + 1]

    cal = Calendar()
    cal.add("prodid", "-//WikiShia Comprehensive Calendar//EN")
    cal.add("version", "2.0")
    cal.add("x-wr-calname", "WikiShia All Events")
    cal.add("x-wr-caldesc", "Auto-updating comprehensive Hijri and Gregorian Shia historical dates from WikiShia.")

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
                    # Skip day 30 in 29-day lunar months
                    continue
                for ev_text in events:
                    cal.add_component(create_ics_event(f"[{day} {month_name}] {ev_text}", target_date, title))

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
                        # Skip Feb 29 on non-leap years
                        continue
                    for ev_text in events:
                        cal.add_component(create_ics_event(f"[Gregorian] {ev_text}", target_date, title))

    with open(OUTPUT_FILE, "wb") as f:
        f.write(cal.to_ical())
    print(f"Successfully generated {OUTPUT_FILE}")


if __name__ == "__main__":
    main()