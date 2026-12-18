"""Compact career context for the single daily overview."""
from collections import Counter
from zoneinfo import ZoneInfo


def career_summary(service, actor) -> tuple[str, ...]:
    applications = service.active_application_views(actor, limit=1000)
    counts = Counter(view.application.status.value.replace('_', ' ') for view in applications)
    status = ', '.join(f"{count} {name}" for name, count in sorted(counts.items()))
    lines = ["**Applications**", f"{len(applications)} active" + (f" — {status}." if status else ".")]
    lines.append("Details: `/applications` · Google Sheets tracker.")
    interviews = service.upcoming_interview_views(actor, days=180, limit=1000)
    upcoming = ["**Upcoming interviews**"]
    if not interviews:
        lines.append("No upcoming interviews recorded in the tracker.")
        return ('\n'.join(lines),)
    for view in interviews[:3]:
        when = view.interview.scheduled_at.astimezone(ZoneInfo(service.timezone_name))
        upcoming.append(f"- {view.opportunity.company} — {view.opportunity.role_title}: {when.strftime('%a %b %d, %I:%M %p').replace(' 0', ' ')}")
    if len(interviews) > 3:
        upcoming.append(f"{len(interviews) - 3} more in `/applications`.")
    return ('\n'.join(lines), '\n'.join(upcoming))
