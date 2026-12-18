from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from app.core.config import load_application_environment


@dataclass(frozen=True, slots=True)
class DiscordBotSettings:
    token: str = field(default="", repr=False)
    guild_id: int | None = None
    owner_user_id: str = ""

    def __post_init__(self) -> None:
        if self.token and (len(self.token) < 20 or any(char.isspace() for char in self.token)):
            raise ValueError("DISCORD_BOT_TOKEN appears malformed")
        if self.guild_id is not None and self.guild_id <= 0:
            raise ValueError("DISCORD_GUILD_ID must be a positive integer")
        if self.owner_user_id and (
            not self.owner_user_id.isdecimal() or int(self.owner_user_id) <= 0
        ):
            raise ValueError("PERSONAL_OPS_OWNER_DISCORD_ID must be a positive integer")

    @property
    def configured_locally(self) -> bool:
        return bool(self.token and self.owner_user_id)

    @classmethod
    def from_values(
        cls, *, token: str, guild_id: str = "", owner_user_id: str
    ) -> "DiscordBotSettings":
        raw_guild_id = guild_id.strip()
        parsed_guild_id: int | None = None
        if raw_guild_id:
            try:
                parsed_guild_id = int(raw_guild_id)
            except ValueError as exc:
                raise ValueError("DISCORD_GUILD_ID must be a positive integer") from exc
        return cls(
            token=token.strip(),
            guild_id=parsed_guild_id,
            owner_user_id=owner_user_id.strip(),
        )

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> "DiscordBotSettings":
        load_application_environment(env_file)
        token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
        raw_guild_id = os.getenv("DISCORD_GUILD_ID", "").strip()
        owner_user_id = os.getenv("PERSONAL_OPS_OWNER_DISCORD_ID", "").strip()
        return cls.from_values(
            token=token,
            guild_id=raw_guild_id,
            owner_user_id=owner_user_id,
        )
