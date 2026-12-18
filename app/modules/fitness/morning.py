from __future__ import annotations

from app.core.actors import ActorContext, ActorSource
from app.core.modules import MorningItem, MorningSection

from .models import WorkoutStatus
from .service import DailyNutrition, FitnessApplicationService, WorkoutDay


_MORNING_ACTOR = ActorContext(
    actor_id="fitness-morning",
    display_name="Fitness morning contributor",
    source=ActorSource.SYSTEM,
)


class FitnessMorningContributor:
    """Contribute exactly two concise, non-judgmental daily fitness items."""

    name = "fitness"
    title = "Fitness"
    priority = 30

    def __init__(self, service: FitnessApplicationService) -> None:
        self.service = service

    def build_morning_section(self) -> MorningSection:
        overview = self.service.overview(_MORNING_ACTOR)
        return MorningSection(
            module=self.name,
            title=self.title,
            items=(
                self._workout_item(overview.today),
                self._protein_item(overview.nutrition),
            ),
            priority=self.priority,
        )

    @staticmethod
    def _workout_item(workout: WorkoutDay) -> MorningItem:
        if workout.workout_type is None:
            return MorningItem(
                title="Today: No workout configured",
                detail="The schedule can be updated in Fitness configuration.",
            )
        name = (
            workout.definition.display_name
            if workout.definition is not None
            else workout.workout_type.replace("_", " ").title()
        )
        if (
            workout.definition is not None
            and not workout.definition.counts_toward_weekly_goal
        ):
            detail = "Recovery / rest day"
        elif workout.status == WorkoutStatus.COMPLETED:
            detail = "Completed"
        elif workout.status == WorkoutStatus.SKIPPED:
            detail = "Skipped"
        else:
            detail = "Not logged"
        return MorningItem(title=f"Today: {name}", detail=detail)

    @staticmethod
    def _protein_item(nutrition: DailyNutrition) -> MorningItem:
        target = _number(nutrition.protein_target_grams)
        if not nutrition.meals:
            return MorningItem(title=f"Protein target: {target}g")
        prefix = "~" if nutrition.contains_estimates else ""
        logged = _number(nutrition.protein_grams)
        if nutrition.unknown_protein_count:
            count = nutrition.unknown_protein_count
            return MorningItem(
                title=f"Protein known: {prefix}{logged} / {target}g",
                detail=(
                    f"{count} logged meal{'s' if count != 1 else ''} "
                    "have unknown protein"
                ),
            )
        detail = (
            "Includes low-confidence rough estimates"
            if nutrition.has_low_confidence
            else "Based on today's logged meals"
        )
        return MorningItem(
            title=f"Protein: {prefix}{logged} / {target}g",
            detail=detail,
        )


def _number(value: float) -> str:
    rounded = round(float(value), 1)
    return str(int(rounded)) if rounded.is_integer() else f"{rounded:.1f}"


__all__ = ["FitnessMorningContributor"]
