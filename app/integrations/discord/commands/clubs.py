from app.application.club_calendars import ClubCalendars
from app.core.commands import CommandResponse


def register_club_commands(registrar, owner_user_id, service):
    clubs = ClubCalendars(owner_user_id, getattr(service, 'calendar_service', None))
    def handler(actor, text, shpe=False):
        clubs.authorization.require_read(actor)
        if text and (not text.isdigit() or not 1 <= int(text) <= 90):
            return CommandResponse(('Choose a number of days from 1 to 90; default is 30.',), single_message=True)
        return clubs.report(actor, only_shpe=shpe, days=int(text or 30))
    for name, only in [('shpe', True)]:
        registrar.register_actor_optional_text_command(name=name, description='Upcoming SHPE events and suggested preparation', option_name='days', option_description='Days ahead: 1 to 90 (default 30)', handler=lambda actor, text, only=only: handler(actor, text, only))
    return clubs
