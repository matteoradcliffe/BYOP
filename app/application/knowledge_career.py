from __future__ import annotations

from app.core.actors import ActorContext
from app.modules.career.service import CareerApplicationService
from app.modules.knowledge.models import KnowledgeAnswer
from app.modules.knowledge.service import KnowledgeApplicationService


class CareerKnowledgeEnricher:
    """Optional application-owned bridge; neither domain imports the other."""

    def __init__(self, knowledge: KnowledgeApplicationService, career: CareerApplicationService | None = None) -> None:
        self.knowledge = knowledge
        self.career = career

    def prepare(
        self,
        actor: ActorContext,
        topic: str,
        *,
        application_id: int | None = None,
    ) -> KnowledgeAnswer:
        context = None
        if application_id is not None:
            if self.career is None:
                raise ValueError("Career is disabled; application context is unavailable")
            application = self.career.get_application(actor, application_id)
            opportunity = self.career.get_opportunity(actor, application.opportunity_id)
            context = " ".join(
                value
                for value in (
                    opportunity.role_title,
                    opportunity.company,
                    opportunity.description_notes,
                    application.notes,
                )
                if value
            )
        return self.knowledge.interview(actor, topic, career_context=context)


__all__ = ["CareerKnowledgeEnricher"]
