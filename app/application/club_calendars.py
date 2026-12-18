"""Anonymous GET-only shared calendar snapshots. Never uses Google credentials."""
import asyncio
import calendar
import csv
import io
import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from app.core.actors import OwnerAuthorizationPolicy
from app.core.commands import CommandResponse
from app.core.config import AppSettings
from app.application.calendar import calendar_event_bounds

SOURCES = {
    "shpe": (os.getenv("OPS_SHPE_SHEET_ID", "").strip(), "SHPE calendar"),
    "latine": (os.getenv("OPS_CLUB_SHEET_ID", "").strip(), "Shared club calendar"),
}
MONTHS = {name.lower(): i for i in range(1, 13) for name in (calendar.month_name[i], calendar.month_abbr[i])}


def club_calendar_enabled() -> bool:
    """Keep the integration available while leaving its UI and worker opt-in."""
    return all(sheet_id for sheet_id, _ in SOURCES.values()) and os.getenv("SHPE_CALENDAR_ENABLED", "false").strip().casefold() in {
        "1", "true", "yes", "on",
    }


def parse_grid(content, tab, year=2026):
    rows = list(csv.reader(io.StringIO(content.replace('\r\r\n', '\n'))))
    month = None
    offset = None
    dates = {}
    events, warnings = [], []
    for number, row in enumerate(rows, 1):
        cells = [c.strip() for c in row]
        if any(re.fullmatch(r'N\s*O\s*T\s*E\s*S', c, re.I) for c in cells):
            dates = {}
            continue
        for col, cell in enumerate(cells):
            match = re.fullmatch(r'([A-Za-z]+)(?:\s+(20\d{2}))?', cell)
            if match and match[1].lower() in MONTHS:
                month = MONTHS[match[1].lower()]
                year = int(match[2]) if match[2] else year
                dates = {}
            if cell.upper() == 'SUN' and [x.upper() for x in cells[col:col+3]] == ['SUN', 'MON', 'TUES']:
                offset = col
        if offset is None or month is None:
            continue
        week = cells[offset:offset+7]
        if any(c.isdigit() for c in week) and all(not c or c.isdigit() for c in week):
            dates = {}
            for col, c in enumerate(week):
                if c:
                    try:
                        day = datetime(year, month, int(c)).date()
                        if (day.weekday()+1) % 7 != col:
                            warnings.append(f'{tab} row {number}: weekday/date mismatch; row skipped.')
                            dates = {}
                            break
                        dates[col] = day.isoformat()
                    except ValueError:
                        warnings.append(f'{tab} row {number}: invalid date.')
            continue
        for col, cell in enumerate(week):
            if not cell or cell.upper() in {'SUN', 'MON', 'TUES', 'WED', 'THURS', 'FRI', 'SAT'} or re.fullmatch(r'[A-Za-z]+(?:\s+20\d{2})?', cell) and cell.split()[0].lower() in MONTHS:
                continue
            if col in dates:
                # Keep each cell intact: one cell may describe multiple events and notes.
                events.append({'date': dates[col], 'text': re.sub(r'\s+', ' ', cell), 'tab': tab, 'row': number, 'column': offset+col+1})
            elif dates:
                warnings.append(f'{tab} row {number}, column {offset+col+1}: text has no date; check original sheet.')
    return events, sorted(set(warnings))


def time_bounds(text):
    """Only explicit, unambiguous AM/PM times; never invent an end time."""
    ranges = list(re.finditer(r'\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*[-–]\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b', text, re.I))
    singles = list(re.finditer(r'\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b', text, re.I))
    def minutes(h, m, suffix):
        h, m = int(h), int(m or 0)
        if not 1 <= h <= 12 or m > 59:
            raise ValueError()
        return h % 12 * 60 + (720 if suffix.lower() == 'pm' else 0) + m
    try:
        if len(ranges) == 1:
            r = ranges[0]
            if any(not (r.start() <= s.start() < r.end()) for s in singles):
                return None
            a = minutes(r[1], r[2], r[3] or r[6])
            b = minutes(r[4], r[5], r[6])
            return (a, b) if b > a else None
        if len(singles) == 1:
            s = singles[0]
            return (minutes(s[1], s[2], s[3]), None)
    except ValueError:
        pass
    return None


class ClubCalendars:
    def __init__(self, owner='', calendar_service=None, settings=None):
        self.settings = settings or AppSettings.from_sources()
        self.directory = Path(self.settings.database_path).parent / 'club-calendars'
        self.authorization = OwnerAuthorizationPolicy(owner_discord_id=owner)
        self.calendar = calendar_service
        self.lock = threading.RLock()

    def load(self, key):
        try:
            return json.loads((self.directory / f'{key}.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {'events': [], 'warnings': [], 'last_sync': None}

    def sync(self):
        if self.settings.offline:
            return
        with self.lock:
            for key, (sid, title) in SOURCES.items():
                if key != 'shpe':
                    continue
                snapshot = self.load(key)
                try:
                    base = f'https://docs.google.com/spreadsheets/d/{sid}'
                    response = requests.get(base + '/htmlview', timeout=20)
                    response.raise_for_status()
                    tabs = re.findall(r'items.push\(\{name: "([^"\n]+)".*?gid: "(\d+)"', response.text)
                    if not tabs or len(tabs) > 36:
                        raise ValueError('Unrecognized sheet tabs')
                    def fetch(item):
                        name, gid = item
                        r = requests.get(base + '/export', params={'format': 'csv', 'gid': gid}, timeout=20)
                        r.raise_for_status()
                        if 'text/csv' not in r.headers.get('Content-Type', '') or len(r.content) > 2_000_000:
                            raise ValueError('Unrecognized calendar export')
                        events, warnings = parse_grid(r.text, name)
                        return {'name': name, 'gid': gid, 'csv': r.text, 'events': events, 'warnings': warnings}
                    with ThreadPoolExecutor(max_workers=5) as pool:
                        raw_tabs = list(pool.map(fetch, tabs))
                    if not any(t['events'] for t in raw_tabs):
                        raise ValueError('No dated entries recognized')
                    snapshot = {'title': title, 'url': base + '/edit', 'last_sync': datetime.now(ZoneInfo(self.settings.timezone)).isoformat(), 'tabs': raw_tabs, 'events': [dict(e, source=key, gid=t['gid']) for t in raw_tabs for e in t['events']], 'warnings': [w for t in raw_tabs for w in t['warnings']]}
                except (requests.RequestException, ValueError):
                    snapshot['error'] = 'Refresh failed; showing last saved copy. Check source access or layout.'
                self.directory.mkdir(parents=True, exist_ok=True)
                path = self.directory / f'{key}.json'
                temporary = path.with_suffix('.tmp')
                temporary.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding='utf-8')
                temporary.replace(path)

    async def worker(self):
        while True:
            await asyncio.to_thread(self.sync)
            await asyncio.sleep(300)

    def shpe_report(self, actor, days=30):
        self.authorization.require_read(actor)
        now = datetime.now(ZoneInfo(self.settings.timezone))
        snapshot = self.load('shpe')
        events = sorted((e for e in snapshot.get('events', [])
                         if now.date().isoformat() <= e['date'] < (now + timedelta(days=days)).date().isoformat()),
                        key=lambda e: e['date'])
        blocks = [f'**SHPE · next {days} days**']
        seen = set()
        for event in events:
            key = (event['date'], event['text'])
            if key in seen:
                continue
            seen.add(key)
            day = datetime.fromisoformat(event['date']).date()
            remaining = (day - now.date()).days
            label = 'Today' if remaining == 0 else 'Tomorrow' if remaining == 1 else f'{remaining} days away'
            blocks.append(f"**{day.strftime('%a, %b %d')} · {label}**\n{event['text']}")
            title = event['text'].casefold()
            if re.fullmatch(r'(fall|spring|winter|summer) break', title):
                continue
            if re.search(r'fundrais|bake sale|profit share', title):
                lead, action = 14, 'Confirm the venue or partner, budget and approval needs; assign promotion, supplies and volunteer shifts. Recheck logistics 2–3 days before.'
            elif re.search(r'exec|executive|e-board|eboard', title):
                lead, action = 3, 'Ask officers for updates, draft the agenda, and identify decisions to make. Share the agenda before the meeting.'
            elif re.search(r'gen\s*bod|general body|gbm', title):
                lead, action = 7, 'Confirm the room and agenda, prepare slides or activities, and assign officer roles. Send the reminder 1–2 days before.'
            elif re.search(r'volunteer|service|habitat', title):
                lead, action = 7, 'Confirm signup deadlines, the organizer contact, transport and required materials. Check who is attending.'
            elif re.search(r'social|bonding|mixer|picnic|game night', title):
                lead, action = 7, 'Confirm the location, activity, budget and headcount; share the invitation and arrange supplies.'
            elif 'prep' in title:
                lead, action = 3, 'List what needs to be ready for the event, divide the work with officers, and confirm materials.'
            else:
                lead, action = 7, 'Check the event details and decide what you need to organize or prepare.'
            tentative = bool(re.search(r'tentative|maybe|\?', title))
            marketing = not re.search(r'exec|executive|e-board|eboard|\bprep\b|deadline|takeover', title)
            if tentative:
                action = 'Confirm whether this event is happening before arranging logistics or publishing a flyer. ' + action
            if marketing and not tentative:
                if remaining == 0:
                    action += ' Today: post a short Instagram story and GroupMe reminder with time and location.'
                elif remaining <= 2:
                    action += ' Now: post an Instagram story and GroupMe reminder; follow up briefly on event day.'
                else:
                    flyer = day - timedelta(days=7)
                    reminder = day - timedelta(days=2)
                    action += f' Marketing: post the flyer on Instagram and GroupMe around {flyer.strftime("%b %d")}; send a story/GroupMe reminder {reminder.strftime("%b %d")}, plus a day-of reminder.'
            if remaining <= lead:
                blocks[-1] += f"\n\n**Suggested preparation:** {action}"
            else:
                begins = day - timedelta(days=lead)
                blocks[-1] += f"\n\n**Suggested preparation:** Start around {begins.strftime('%b %d')} ({lead} days before). {action}"
        if not events:
            blocks.append('No upcoming dated SHPE events in the saved calendar for this window.')
        stamp = snapshot.get('last_sync')
        status = snapshot.get('error', '')
        if not stamp or (now - datetime.fromisoformat(stamp)).total_seconds() > 900:
            status = status or 'Saved calendar may be out of date; refresh runs while the bot is on.'
        blocks.append(f"[SHPE calendar](https://docs.google.com/spreadsheets/d/{SOURCES['shpe'][0]}/edit)" + (f'\n{status}' if status else ''))
        return CommandResponse(tuple(blocks), single_message=True)

    def report(self, actor, only_shpe=False, days=7):
        self.authorization.require_read(actor)
        if only_shpe:
            return self.shpe_report(actor, days)
        # Worker refreshes every five minutes; commands use the cached snapshot immediately.
        now = datetime.now(ZoneInfo(self.settings.timezone))
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        days = max(1, min(90, int(days)))
        end = start + timedelta(days=days)
        snapshots = {key: self.load(key) for key in SOURCES}
        all_events = sorted([e for s in snapshots.values() for e in s['events'] if start.date().isoformat() <= e['date'] < end.date().isoformat()], key=lambda e: (e['date'], e['source']))
        selected = [e for e in all_events if not only_shpe or e['source'] == 'shpe']
        personal, calendar_status = [], ''
        if self.calendar:
            try:
                personal = self.calendar.events_between(actor, start, end)
            except Exception:
                calendar_status = 'Personal Calendar unavailable; personal conflicts could not be checked.'
        else:
            calendar_status = 'Personal Calendar unavailable; personal conflicts could not be checked.'
        blocks = [f"**{'SHPE' if only_shpe else 'Clubs'} · next {days} days**\nTimes are {self.settings.timezone}. Each bullet preserves one sheet cell; tentative plans stay tentative."]
        for key, (sid, title) in SOURCES.items():
            s = snapshots[key]
            sync = s.get('last_sync')
            stamp = datetime.fromisoformat(sync).strftime('%b %d, %I:%M %p') if sync else 'not synced yet'
            stale = not sync or (now-datetime.fromisoformat(sync)).total_seconds() > 900
            status = s.get('error') or ('Saved copy is stale; bot sync may be paused.' if stale else 'Read-only sync every 5 minutes while the bot runs.')
            blocks.append(f"[{title}](https://docs.google.com/spreadsheets/d/{sid}/edit)\nLast synced: {stamp}. {status}" + (f"\n{len(s['warnings'])} undated/layout issue(s) excluded; check the sheet." if s.get('warnings') else ''))
        if calendar_status:
            blocks.append(calendar_status)
        for e in selected:
            issues = []
            bounds = time_bounds(e['text'])
            day = datetime.fromisoformat(e['date']).replace(tzinfo=now.tzinfo)
            for p in personal:
                a, b = calendar_event_bounds(p, self.settings.timezone)
                if not (day < b and a < day+timedelta(days=1)):
                    continue
                label = 'Same day; timing unclear'
                if bounds and not p.all_day:
                    x = day+timedelta(minutes=bounds[0])
                    if bounds[1] is not None:
                        y = day+timedelta(minutes=bounds[1])
                        if not (x < b and a < y):
                            continue
                        label = 'Time overlap'
                    elif a <= x < b:
                        label = 'On your calendar at this start time'
                    elif b <= x:
                        continue
                    else:
                        label = 'Same day; end time unknown'
                issues.append(f'{label}: {p.title}')
            others = [o for o in all_events if o is not e and o['date'] == e['date'] and o['text'].casefold() != e['text'].casefold()]
            for o in others:
                ob = time_bounds(o['text'])
                if bounds and ob and bounds[1] is not None and ob[1] is not None:
                    if bounds[0] < ob[1] and ob[0] < bounds[1]:
                        issues.append(f"Club time overlap: {o['text']}")
                else:
                    issues.append(f"Same-day club entry; timing unclear: {o['source']}")
            uncertain = [i for i in issues if i.startswith('Same day;')]
            issues = [i for i in issues if not i.startswith('Same day;')]
            if uncertain:
                issues.append(f'{len(uncertain)} other personal Calendar item(s) that day; timing needs checking.')
            issues = list(dict.fromkeys(issues))
            blocks.append(f"**{day.strftime('%a, %b %d')} · {'SHPE' if e['source']=='shpe' else 'Latine orgs'}**\n{e['text']}" + ('\nTime not listed or ambiguous.' if not bounds else '\nEnd time not listed.' if bounds[1] is None else '') + ('\n'+'\n'.join('- '+i for i in issues) if issues else ''))
        if not selected:
            blocks.append('No upcoming dated entries in the saved copy for this window.')
        return CommandResponse(tuple(blocks), single_message=True)
