"""Read local syllabus notes for class-day context; Calendar owns deadlines."""
import json
import logging
from pathlib import Path
import re

from app.core.config import config_file

LOGGER = logging.getLogger(__name__)
RESOURCE_PATH = config_file('class_readings.json')


def reading_catalog():
    try:
        return json.loads(RESOURCE_PATH.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'courses': {}}


def topic_overview(profile, entry):
    topic = entry.get('topic', '')
    if any(word in topic.casefold() for word in ('no class', 'deadline', 'withdraw', 'add/drop')):
        return ''
    if 'midterm' in topic.casefold() or 'final' in topic.casefold() or 'review' in topic.casefold():
        return 'Use the saved course schedule and instructor materials to prepare for this assessment or review session.'
    for phrase, summary in profile.get('summaries', {}).items():
        if phrase in topic.casefold():
            return summary
    return profile.get('overview', '')


def reading_lines(profile, entry, catalog):
    reading = entry.get('reading', '')
    timing = entry.get('reading_timing', profile.get('reading_timing', 'unspecified'))
    read_label = {
        'before': 'Read before class',
        'after': 'Read after class',
        'in_class': 'Read in class',
        'recommended_before': 'Read before class (recommended)',
    }.get(timing, 'Read (timing not specified)')
    if reading and re.search(r'\bin.class reading\b', reading, re.IGNORECASE):
        return ['**In-class reading exercise** · No advance reading assigned.']
    title = profile.get('title', '').split(' — ', 1)[0]
    abbreviation = profile.get('abbreviation')
    if abbreviation == 'PLP' and reading:
        reading = re.sub(r'\bPLP\s*(\d+(?:\.\d+)?(?:\s*[-–]\s*\d+(?:\.\d+)?)?)',
                         lambda m: title + (', sections ' if '.' in m[1] else ', chapter ' if not re.search(r'[-–]', m[1]) else ', chapters ') + m[1], reading)
    elif abbreviation and reading:
        reading = re.sub(r'\b' + re.escape(abbreviation) + r'\b', title, reading)
    if profile.get('url'):
        label = reading or title
        line = f"**{read_label if reading else 'Reference'}:** [{label}]({profile['url']})"
    elif reading:
        line = f'**{read_label}:** {reading}'
        if profile.get('access') == 'Your physical copy':
            line += ' · Your physical copy'
        elif profile:
            line += ' · Course reserves'
    elif profile:
        line = f'**Reference:** {title}'
    else:
        return []
    library_url = catalog.get('certification_library', {}).get('url')
    if profile.get('access', '').casefold().startswith("o'reilly") and library_url:
        line += f" · [Library sign-in]({library_url})"
    return [line]


def is_class_title(title):
    """Deadlines naming a course are not evidence of a class meeting."""
    return not re.search(r'\b(due|deadline|exam|quiz|lab|assignment|project|homework|midterm|final)\b', title, re.IGNORECASE)


def academic_blocks(directory: Path | None, day, *, schedule_titles=()) -> tuple[str, ...]:
    if directory is None:
        return ()
    blocks = []
    catalog = reading_catalog()
    def normalized(value):
        return re.sub(r'[^a-z0-9]', '', value.casefold())
    for path in sorted((directory / 'syllabi').glob('*.json')):
        try:
            course = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(course, dict) or not course.get('short_name'):
                continue
            profile = catalog['courses'].get(course['short_name'], {})
            lines = []
            entries = course.get('meetings') or course.get('topics') or []
            matches = [entry for entry in entries if isinstance(entry, dict) and entry.get('date') == day.isoformat()]
            scheduled = any(normalized(alias) in normalized(title)
                            for alias in profile.get('aliases', []) for title in schedule_titles if is_class_title(title))
            if not matches and scheduled:
                matches = [{}]
            for entry in matches:
                # Imports use either meetings or dated topics. Week-only topics
                # cannot be assigned to a specific day and are skipped.
                if entry.get('topic'):
                    lines.append(f"**{entry['topic']}**")
                # Keep preparation focused on readings; saved topic/course
                # overviews are not summaries of the assigned reading itself.
                lines.extend(reading_lines(profile, entry, catalog))
                if entry.get('note'):
                    lines.append(entry['note'])
            if lines:
                blocks.append(f"**{course['short_name']} — Class preparation**\n\n" + '\n\n'.join(lines))
        except (OSError, ValueError, TypeError, KeyError):
            LOGGER.warning('A saved syllabus could not be read: %s', path.name)
    return tuple(blocks)
