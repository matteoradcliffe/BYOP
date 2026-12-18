"""Discord transports and future command registration adapters."""

from .webhook import DiscordWebhookClient, is_discord_webhook_url, is_safe_public_url

__all__ = ["DiscordWebhookClient", "is_discord_webhook_url", "is_safe_public_url"]
