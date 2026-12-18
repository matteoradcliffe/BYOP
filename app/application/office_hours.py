"""Syllabus office hours displayed independently of class meeting days."""
import json
from pathlib import Path

CATALOG_PATH = Path(__file__).resolve().parents[2] / 'config' / 'office_hours.json'


def office_hours_blocks(day):
    try:
        catalog = json.loads(CATALOG_PATH.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return ()
    if not catalog['starts_on'] <= day.isoformat() <= catalog['ends_on']:
        return ()
    lines = [f"- **{entry['course']}** · {entry['person']} · {entry['time']} · {entry['location']}"
             for entry in catalog['entries'] if day.weekday() in entry['days']]
    if not lines:
        return ()
    return ('**Office hours · Eastern time**\n' + '\n'.join(lines)
            + '\nRegular syllabus hours; check changes during breaks.',)
