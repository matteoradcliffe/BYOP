"""Early preparation suggestions from live Calendar deadlines."""
import json
from datetime import timedelta
from pathlib import Path
import re

from app.application.academic_context import reading_catalog
from app.integrations.calendar.models import CalendarError

DEFAULT_LEADS = {'exam': 14, 'project': 14, 'quiz': 5, 'assignment': 7}


def study_blocks(calendar, actor, day, directory=None):
    if calendar is None:
        return ()
    now = calendar.current_time()
    try:
        events = calendar.events_between(actor, now, now + timedelta(days=45))
    except CalendarError:
        return ('**Study ahead**\nCalendar unavailable; preparation reminders could not be checked.',)
    settings = {}
    path = Path(directory) / 'study-plan.json' if directory else None
    if path and path.exists():
        try:
            settings = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(settings, dict):
                settings = {}
        except (OSError, ValueError):
            settings = {}
    overrides = settings.get('events', {})
    if not isinstance(overrides, dict):
        overrides = {}
    suggestions = []
    courses = reading_catalog()['courses']
    for event in events:
        course = next((name for name in courses if re.search(
            re.escape(name).replace(r'\ ', r'\s*'), event.title, re.I)), None)
        if not course or re.search(r'\b(tbd|tbc|tentative|review|study)\b', event.title, re.I):
            continue
        if str(event.status) in ('cancelled', 'tentative'):
            continue
        title = event.title.casefold()
        kind = ('exam' if re.search(r'\b(exam|midterm|final)\b', title) else
                'quiz' if re.search(r'\bquiz\b', title) else
                'project' if re.search(r'\b(project|essay|paper)\b', title) else
                'assignment' if re.search(r'\b(due|assignment|homework|hw\d*|lab)\b', title) else None)
        if kind is None:
            continue
        key = event.calendar_id + ':' + event.id
        override = overrides.get(key, {})
        if not isinstance(override, dict):
            override = {}
        if override.get('completed') is True:
            continue
        due = event.start_date if event.all_day else event.starts_at.astimezone(calendar.timezone).date()
        remaining = (due - day).days
        lead = override.get('lead_days', DEFAULT_LEADS[kind])
        if not isinstance(lead, int) or isinstance(lead, bool) or not 1 <= lead <= 44:
            lead = DEFAULT_LEADS[kind]
        if not 0 <= remaining <= lead:
            continue
        action = override.get('next_step') if override.get('next_step_date', day.isoformat()) == day.isoformat() else None
        if not isinstance(action, str) or not action.strip():
            action = ('Review the covered topics and try practice questions.' if kind in ('exam', 'quiz')
                      else 'Read the prompt, break it into steps, and start the first part.')
        label = 'Due today' if remaining == 0 else 'Tomorrow' if remaining == 1 else f'{remaining} days away'
        clean_title = ' '.join(event.title.replace('`', "'").split())[:180]
        suggestions.append((due, f'- **{clean_title}** · {due.strftime("%b %d")} ({label})\n  {action[:300]}'))
    suggestions.sort(key=lambda item: item[0])
    if not suggestions:
        return ()
    lines = [text for _, text in suggestions[:6]]
    if len(suggestions) > 6:
        lines.extend(text.split('\n', 1)[0] for _, text in suggestions[6:])
    return ('**Study ahead · suggested preparation**\n' + '\n'.join(lines),)
