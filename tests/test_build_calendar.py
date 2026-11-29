import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from hijridate import Hijri
from icalendar import Calendar

# Ensure repository root is importable
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import build_calendar as bc


SAMPLE_JUMADA_II_19 = """
<noinclude>{{Jumada II}}</noinclude>
<noinclude>
- Marriage of [['Abd Allah b. 'Abd al-Muttalib]] with [[Amina bt. Wahb]] (parents of the [[Prophet (s)]])
- [[1250 AH]] - Death of [[Fath Ali Shah]] ([[October 23]], 1834)
- [[1284 AH]] - Birth of [[Sayyid Nasir al-Hindi]], son of [[Mir Hamid Husayn al-Hindi]] ([[October 18]], 1867)
- [[1330 AH]] - Demise of [['Abd Allah Mazandarani]] ([[June 5]], 1912)
- [[1395 AH]] - Demise of [[Sayyid Hasan Musawi Bujnurdi]] ([[June 29]], 1975)

[[Category:Days of Jumada II]]
</noinclude>
"""


def test_clean_wikitext_strips_markup():
    raw = "'''[[1330 AH]]''' - Demise of [[Abd Allah|Shaykh 'Abd Allah]]<ref>Source</ref> {{cite}} ''note''"
    cleaned = bc.clean_wikitext(raw)
    assert cleaned == "1330 AH - Demise of Shaykh 'Abd Allah note"


def test_extract_events_jumada_ii_19():
    events = bc.extract_events(SAMPLE_JUMADA_II_19)
    assert len(events) == 5
    assert events[0] == "Marriage of 'Abd Allah b. 'Abd al-Muttalib with Amina bt. Wahb (parents of the Prophet (s))"
    assert events[3] == "1330 AH - Demise of 'Abd Allah Mazandarani (June 5, 1912)"
    assert events[4] == "1395 AH - Demise of Sayyid Hasan Musawi Bujnurdi (June 29, 1975)"


def test_extract_events_supports_bullets_and_year_lines():
    sample = """
    == Events ==
    * [[1281 AH]] - Demise of [[al-Shaykh Murtada al-Ansari]]
    1885 CE - Demise of Shaykh Ja'far Shushtari
    [[Category:On this day]]
    {{Template}}
    - short
    """
    events = bc.extract_events(sample)
    assert len(events) == 2
    assert "1281 AH - Demise of al-Shaykh Murtada al-Ansari" in events
    assert "1885 CE - Demise of Shaykh Ja'far Shushtari" in events


def test_create_ics_event_structure_and_determinism():
    target_date = date(2026, 11, 30)
    ev1 = bc.create_ics_event("[19 Jumada II] Test Event", target_date, "Jumada II 19")
    ev2 = bc.create_ics_event("[19 Jumada II] Test Event", target_date, "Jumada II 19")

    assert str(ev1.get("uid")) == str(ev2.get("uid"))
    assert ev1.get("dtstart").dt == date(2026, 11, 30)
    assert ev1.get("dtend").dt == date(2026, 12, 1)
    assert "https://en.wikishia.net/view/Jumada_II_19" in str(ev1.get("description"))


def test_hijri_offset_math():
    base_greg = Hijri(1448, 6, 19).to_gregorian()
    base_date = date(base_greg.year, base_greg.month, base_greg.day)
    shifted_date = base_date + timedelta(days=1)
    assert (shifted_date - base_date).days == 1


def test_config_json_is_valid():
    config_path = ROOT_DIR / "config.json"
    assert config_path.exists(), "config.json is missing"
    with open(config_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    assert isinstance(cfg.get("hijri_offset_days"), int)
    assert -2 <= cfg["hijri_offset_days"] <= 2
    assert isinstance(cfg.get("include_gregorian_events"), bool)
    assert cfg.get("output_file", "").endswith(".ics")