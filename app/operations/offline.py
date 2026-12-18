from __future__ import annotations

from app.integrations.calendar import CalendarProviderError, CalendarProviderStatus
from app.integrations.email import EmailProviderError, EmailProviderStatus


class OfflineCalendarProvider:
    provider = "offline"
    def status(self):
        return CalendarProviderStatus("offline", False, False, "Offline mode is enabled.")
    def authorize(self):
        raise CalendarProviderError(code="offline_mode")
    def list_calendars(self):
        raise CalendarProviderError(code="offline_mode")
    def get_events(self, start, end, calendar_ids=None):
        del start, end, calendar_ids
        raise CalendarProviderError(code="offline_mode")


class OfflineEmailProvider:
    provider = "offline"
    def status(self):
        return EmailProviderStatus("offline", False, False, "Offline mode is enabled.")
    def authorize(self):
        raise EmailProviderError(code="offline_mode")
    def list_messages(self, *, days=7, limit=50):
        del days, limit
        raise EmailProviderError(code="offline_mode")
    def list_starred_messages(self, *, limit=100):
        del limit
        raise EmailProviderError(code="offline_mode")
    def get_message(self, message_id):
        del message_id
        raise EmailProviderError(code="offline_mode")
    def get_thread(self, thread_id):
        del thread_id
        raise EmailProviderError(code="offline_mode")
