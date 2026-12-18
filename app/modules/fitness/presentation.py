from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date

from app.core.commands import CommandResponse

from .models import ConfidenceLevel, EstimationMethod, Meal, WorkoutLog, WorkoutStatus
from .service import DailyNutrition, FitnessOverview, FitnessWeekView, WorkoutDay


def render_fitness_overview(view: FitnessOverview) -> CommandResponse:
    workout_name = _workout_name(view.today)
    workout_status = _workout_status(view.today)
    nutrition = view.nutrition
    protein_prefix = "~" if nutrition.contains_estimates else ""
    protein = (
        f"{protein_prefix}{_number(nutrition.protein_grams)} / "
        f"{_number(nutrition.protein_target_grams)}g"
    )
    if nutrition.unknown_protein_count:
        protein += (
            f" known ({nutrition.unknown_protein_count} "
            f"meal{'s' if nutrition.unknown_protein_count != 1 else ''} unknown)"
        )
    consistency = (
        f"{view.week.completed_count} / {view.week.scheduled_count} "
        "counted sessions completed"
        if view.week.scheduled_count
        else "No counted training sessions configured this week"
    )
    blocks = [
        "**Fitness Overview**",
        f"**Today:** {_text(workout_name, 120)} - {workout_status}",
        f"**Protein today:** {protein}",
        f"**This week:** {consistency}",
    ]
    if nutrition.has_low_confidence:
        blocks.append(
            "Some nutrition values are low-confidence rough estimates because "
            "portion details were limited."
        )
    return CommandResponse(tuple(blocks))


def render_workout(
    workout: WorkoutDay,
    *,
    heading: str | None = None,
) -> CommandResponse:
    title = heading or _date_heading(workout.scheduled_date)
    definition = workout.definition
    if workout.workout_type is None:
        return CommandResponse(
            (
                f"**{_text(title, 80)}**",
                "No workout is configured for this day.",
            )
        )
    name = _workout_name(workout)
    blocks = [f"**{_text(title, 80)} - {_text(name, 120)}**"]
    if definition is not None and definition.exercises:
        exercise_lines = [
            _exercise_line(index, exercise)
            for index, exercise in enumerate(definition.exercises[:20], start=1)
        ]
        blocks.append("\n".join(exercise_lines))
    elif definition is not None and not definition.counts_toward_weekly_goal:
        blocks.append("Recovery / rest day. Follow the configured notes if useful.")
    else:
        blocks.append("No exercise details are configured for this workout.")
    if definition is not None and definition.notes:
        blocks.append(f"**Notes:** {_text(definition.notes, 400)}")
    blocks.append(f"**Status:** {_workout_status(workout)}")
    return CommandResponse(tuple(blocks))


def render_fitness_week(view: FitnessWeekView) -> CommandResponse:
    lines = []
    for day in view.days[:7]:
        name = _workout_name(day)
        marker = {
            WorkoutStatus.COMPLETED: "[completed]",
            WorkoutStatus.SKIPPED: "[skipped]",
            WorkoutStatus.SCHEDULED: (
                "[not logged]" if day.counts_toward_weekly_goal else ""
            ),
            None: "",
        }[day.status]
        line = f"- **{day.scheduled_date.strftime('%A')}** - {_text(name, 100)}"
        if marker:
            line += f" {marker}"
        lines.append(line)
    denominator = (
        f"Completed: {view.completed_count} / {view.scheduled_count} counted sessions"
        if view.scheduled_count
        else "No counted training sessions are configured this week."
    )
    return CommandResponse(
        (
            "**Fitness - This Week**",
            "\n".join(lines),
            denominator,
        )
    )


def render_workout_history(
    logs: Sequence[WorkoutLog],
    *,
    limit: int = 12,
) -> CommandResponse:
    limit = _bounded_limit(limit, maximum=20)
    if not logs:
        return CommandResponse(
            ("**Workout History**", "No workout activity has been logged yet.")
        )
    lines = [
        _workout_log_line(log)
        for log in tuple(logs)[:limit]
    ]
    if len(logs) > limit:
        lines.append(f"- ...and {len(logs) - limit} more")
    return CommandResponse(("**Workout History**", "\n".join(lines)))


def render_workout_log_result(
    workout: WorkoutLog,
    *,
    action: str,
) -> CommandResponse:
    status = workout.status.value.replace("_", " ").title()
    notes = f"\nNotes: {_text(workout.notes, 300)}" if workout.notes else ""
    return CommandResponse(
        (
            f"**Workout {_text(action, 40)}**",
            (
                f"#{workout.id} **{_label(workout.workout_type)}** - "
                f"{workout.scheduled_date.strftime('%a, %b %d')} - {status}{notes}"
            ),
        )
    )


def render_meal_logged(meal: Meal, nutrition: DailyNutrition) -> CommandResponse:
    blocks = [
        "**Meal Logged**",
        f"#{meal.id} **{_text(meal.description, 180)}**",
        _meal_macros(meal),
        (
            f"**Confidence:** {_label(meal.confidence.value)}\n"
            f"**Reason:** {_text(meal.estimation_reason or 'No estimate reason provided.', 300)}"
        ),
        _protein_progress(nutrition),
    ]
    return CommandResponse(tuple(blocks))


def render_meals(
    nutrition: DailyNutrition,
    *,
    limit: int = 10,
) -> CommandResponse:
    limit = _bounded_limit(limit, maximum=15)
    if not nutrition.meals:
        return CommandResponse(
            (
                "**Meals Today**",
                "No meals have been logged for this local day.",
                _protein_progress(nutrition),
            )
        )
    lines = [_meal_line(meal) for meal in nutrition.meals[:limit]]
    if len(nutrition.meals) > limit:
        lines.append(f"- ...and {len(nutrition.meals) - limit} more")
    blocks = ["**Meals Today**", "\n".join(lines), _daily_macros(nutrition)]
    if nutrition.has_low_confidence:
        blocks.append(
            "Low-confidence entries are rough estimates; add portion details or "
            "manual label values for a more useful log."
        )
    return CommandResponse(tuple(blocks))


def render_protein(
    nutrition: DailyNutrition,
    *,
    meal_limit: int = 8,
) -> CommandResponse:
    meal_limit = _bounded_limit(meal_limit, maximum=12)
    prefix = "~" if nutrition.contains_estimates else ""
    if nutrition.protein_target_reached:
        progress = (
            f"Target reached - {prefix}{_number(nutrition.protein_grams)}g logged "
            f"against {_number(nutrition.protein_target_grams)}g."
        )
    elif nutrition.unknown_protein_count:
        progress = (
            f"Target: {_number(nutrition.protein_target_grams)}g\n"
            f"Logged (known): {prefix}{_number(nutrition.protein_grams)}g\n"
            "Remaining from known entries: "
            f"{_number(nutrition.protein_remaining_grams)}g"
        )
    else:
        progress = (
            f"Target: {_number(nutrition.protein_target_grams)}g\n"
            f"Logged: {prefix}{_number(nutrition.protein_grams)}g\n"
            f"Remaining: {_number(nutrition.protein_remaining_grams)}g"
        )
    blocks = ["**Protein Today**", progress]
    if nutrition.meals:
        lines = [_meal_protein_line(meal) for meal in nutrition.meals[:meal_limit]]
        if len(nutrition.meals) > meal_limit:
            lines.append(f"- ...and {len(nutrition.meals) - meal_limit} more")
        blocks.append("**Meals**\n" + "\n".join(lines))
    else:
        blocks.append("No meals have been logged for this local day.")
    if nutrition.has_low_confidence:
        blocks.append(
            "Low-confidence note: at least one entry is a rough estimate, so the "
            "total is approximate."
        )
    if nutrition.unknown_protein_count:
        count = nutrition.unknown_protein_count
        blocks.append(
            f"Protein is unknown for {count} logged meal"
            f"{'s' if count != 1 else ''}; remaining protein is based only on "
            "known values."
        )
    return CommandResponse(tuple(blocks))


def render_meal_result(meal: Meal, *, action: str) -> CommandResponse:
    return CommandResponse(
        (
            f"**Meal {_text(action, 40)}**",
            f"#{meal.id} **{_text(meal.description, 180)}**\n{_meal_macros(meal)}",
        )
    )


def _workout_name(workout: WorkoutDay) -> str:
    if workout.definition is not None:
        return workout.definition.display_name
    if workout.workout_type:
        return _label(workout.workout_type)
    return "No workout configured"


def _workout_status(workout: WorkoutDay) -> str:
    if workout.log is None:
        if workout.workout_type is None:
            return "No workout configured"
        if workout.definition is not None and not workout.definition.counts_toward_weekly_goal:
            return "Recovery / rest day"
        return "Not logged"
    return workout.log.status.value.replace("_", " ").title()


def _exercise_line(index: int, exercise: object) -> str:
    name = _text(str(getattr(exercise, "name", "Exercise")), 120)
    sets = str(getattr(exercise, "sets", "") or "").strip()
    reps = str(getattr(exercise, "reps", "") or "").strip()
    notes = str(getattr(exercise, "notes", "") or "").strip()
    prescription = " x ".join(value for value in (sets, reps) if value)
    suffix = f" - {_text(prescription, 80)}" if prescription else ""
    if notes:
        suffix += f" - {_text(notes, 140)}"
    return f"{index}. **{name}**{suffix}"


def _workout_log_line(log: WorkoutLog) -> str:
    return (
        f"- #{log.id} **{_label(log.workout_type)}** - "
        f"{log.scheduled_date.strftime('%a, %b %d')} - "
        f"{_label(log.status.value)}"
    )


def _meal_macros(meal: Meal) -> str:
    estimated = meal.estimation_method != EstimationMethod.MANUAL
    return "\n".join(
        (
            f"Protein: {_macro(meal.estimated_protein_g, 'g', estimated)}",
            f"Carbs: {_macro(meal.estimated_carbs_g, 'g', estimated)}",
            f"Fat: {_macro(meal.estimated_fat_g, 'g', estimated)}",
            f"Calories: {_macro(meal.estimated_calories, '', estimated)}",
        )
    )


def _meal_line(meal: Meal) -> str:
    label = _text(meal.meal_type or "Meal", 40)
    confidence = _label(meal.confidence.value)
    return (
        f"- #{meal.id} **{label}** - {_text(meal.description, 120)} - "
        f"protein {_macro(meal.estimated_protein_g, 'g', meal.estimation_method != EstimationMethod.MANUAL)} "
        f"({confidence} confidence)"
    )


def _meal_protein_line(meal: Meal) -> str:
    label = _text(meal.meal_type or meal.description, 90)
    return (
        f"- {label} - "
        f"{_macro(meal.estimated_protein_g, 'g', meal.estimation_method != EstimationMethod.MANUAL)}"
    )


def _daily_macros(nutrition: DailyNutrition) -> str:
    estimated = nutrition.contains_estimates
    protein = _daily_total(
        nutrition.protein_grams, nutrition.unknown_protein_count, "g", estimated
    )
    carbs = _daily_total(
        nutrition.carbs_grams, nutrition.unknown_carb_count, "g", estimated
    )
    fat = _daily_total(
        nutrition.fat_grams, nutrition.unknown_fat_count, "g", estimated
    )
    calories = _daily_total(
        nutrition.calories, nutrition.unknown_calorie_count, "", estimated
    )
    return (
        "**Daily totals**\n"
        f"Protein: {protein} | Carbs: {carbs} | Fat: {fat} | Calories: {calories}"
    )


def _protein_progress(nutrition: DailyNutrition) -> str:
    prefix = "~" if nutrition.contains_estimates else ""
    if nutrition.protein_target_reached:
        return (
            f"**Protein today:** Target reached - "
            f"{prefix}{_number(nutrition.protein_grams)} / "
            f"{_number(nutrition.protein_target_grams)}g logged."
        )
    if nutrition.unknown_protein_count:
        count = nutrition.unknown_protein_count
        return (
            f"**Protein today:** {prefix}{_number(nutrition.protein_grams)} / "
            f"{_number(nutrition.protein_target_grams)}g known - "
            f"{count} meal{'s' if count != 1 else ''} unknown"
        )
    return (
        f"**Protein today:** {prefix}{_number(nutrition.protein_grams)} / "
        f"{_number(nutrition.protein_target_grams)}g - "
        f"{_number(nutrition.protein_remaining_grams)}g remaining"
    )


def _daily_total(
    value: float,
    unknown_count: int,
    unit: str,
    estimated: bool,
) -> str:
    if unknown_count:
        if value == 0:
            return f"unknown ({unknown_count} meal{'s' if unknown_count != 1 else ''})"
        return (
            f"{'~' if estimated else ''}{_number(value)}{unit} known + "
            f"{unknown_count} unknown"
        )
    return f"{'~' if estimated else ''}{_number(value)}{unit}"


def _macro(value: float | None, unit: str, estimated: bool) -> str:
    if value is None:
        return "unknown"
    return f"{'~' if estimated else ''}{_number(value)}{unit}"


def _number(value: float) -> str:
    rounded = round(float(value), 1)
    return str(int(rounded)) if rounded.is_integer() else f"{rounded:.1f}"


def _date_heading(value: date) -> str:
    return value.strftime("Workout - %A, %b %d")


def _label(value: str) -> str:
    return _text(value.replace("_", " ").title(), 120)


def _text(value: str, limit: int) -> str:
    normalized = " ".join(value.split())
    if len(normalized) > limit:
        normalized = normalized[: max(1, limit - 3)].rsplit(" ", 1)[0] + "..."
    return re.sub(r"([\\`*_~|\[\]])", r"\\\1", normalized)


def _bounded_limit(value: int, *, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("limit must be a positive integer")
    return min(value, maximum)


__all__ = [
    "render_fitness_overview",
    "render_fitness_week",
    "render_meal_logged",
    "render_meal_result",
    "render_meals",
    "render_protein",
    "render_workout",
    "render_workout_history",
    "render_workout_log_result",
]
