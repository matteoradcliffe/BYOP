from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ActorSource(StrEnum):
    CLI = "cli"
    DISCORD = "discord"
    SYSTEM = "system"


@dataclass(frozen=True, slots=True)
class ActorContext:
    """Interface-neutral identity attached to an application operation."""

    actor_id: str
    display_name: str
    source: ActorSource

    @classmethod
    def local_cli(cls) -> "ActorContext":
        return cls(actor_id="local-owner", display_name="Local owner", source=ActorSource.CLI)


class AuthorizationError(PermissionError):
    """Raised when an actor cannot access a Personal Ops operation."""


@dataclass(frozen=True, slots=True)
class OwnerAuthorizationPolicy:
    owner_discord_id: str = ""
    discord_reads_public: bool = False

    def require_read(self, actor: ActorContext) -> None:
        if actor.source in {ActorSource.CLI, ActorSource.SYSTEM}:
            return
        if actor.source == ActorSource.DISCORD and (
            self.discord_reads_public or self._is_discord_owner(actor)
        ):
            return
        raise AuthorizationError(
            "This Personal Ops information is not available to this actor"
        )

    def require_mutation(self, actor: ActorContext) -> None:
        if actor.source in {ActorSource.CLI, ActorSource.SYSTEM}:
            return
        if actor.source == ActorSource.DISCORD and self._is_discord_owner(actor):
            return
        raise AuthorizationError("This actor cannot modify Personal Ops data")

    def _is_discord_owner(self, actor: ActorContext) -> bool:
        return bool(self.owner_discord_id) and actor.actor_id == self.owner_discord_id
