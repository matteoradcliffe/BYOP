from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from .actors import ActorContext


@dataclass(frozen=True, slots=True)
class CommandResponse:
    """Discord-neutral output shared by CLI and interactive adapters."""

    blocks: tuple[str, ...]
    single_message: bool = False

    def __post_init__(self) -> None:
        cleaned = tuple(block.strip() for block in self.blocks if block.strip())
        if not cleaned:
            raise ValueError("A command response must contain at least one block")
        object.__setattr__(self, "blocks", cleaned)

    def as_text(self) -> str:
        return "\n\n".join(self.blocks)


NoArgumentHandler = Callable[[], CommandResponse]
OptionalTextHandler = Callable[[str | None], CommandResponse]
ActorHandler = Callable[[ActorContext], CommandResponse]
ActorIntegerHandler = Callable[[ActorContext, int], CommandResponse]
ActorTextHandler = Callable[[ActorContext, str], CommandResponse]
ActorOptionalTextHandler = Callable[[ActorContext, str | None], CommandResponse]


class DiscordCommandRegistrar(Protocol):
    """Narrow registration boundary implemented by the Discord integration."""

    def register_command(
        self,
        name: str,
        description: str,
        handler: NoArgumentHandler,
    ) -> None: ...

    def register_optional_text_command(
        self,
        name: str,
        description: str,
        option_name: str,
        option_description: str,
        handler: OptionalTextHandler,
    ) -> None: ...

    def register_actor_command(
        self,
        name: str,
        description: str,
        handler: ActorHandler,
    ) -> None: ...

    def register_actor_integer_command(
        self,
        name: str,
        description: str,
        option_name: str,
        option_description: str,
        handler: ActorIntegerHandler,
    ) -> None: ...

    def register_actor_text_command(
        self,
        name: str,
        description: str,
        option_name: str,
        option_description: str,
        handler: ActorTextHandler,
    ) -> None: ...

    def register_actor_optional_text_command(
        self,
        name: str,
        description: str,
        option_name: str,
        option_description: str,
        handler: ActorOptionalTextHandler,
    ) -> None: ...
