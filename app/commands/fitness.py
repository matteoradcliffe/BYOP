from __future__ import annotations

import argparse
import math
import sqlite3
import sys
from datetime import date, timedelta

from app.application.bootstrap import create_command_service
from app.application.commands import PersonalOpsCommandService
from app.core.actors import ActorContext, AuthorizationError
from app.core.commands import CommandResponse
from app.core.config import AppSettings
from app.core.logging import configure_logging
from app.modules.fitness.models import WorkoutStatus
from app.modules.fitness.presentation import (
    render_meal_logged,
    render_meal_result,
    render_meals,
    render_protein,
    render_workout_history,
    render_workout_log_result,
)
from app.modules.fitness.service import (
    DuplicateWorkoutLogError,
    FitnessApplicationService,
    FitnessNotFoundError,
    NoWorkoutConfiguredError,
)


FITNESS_COMMANDS = frozenset({"fitness"})


def register_fitness_commands(subparsers: argparse._SubParsersAction) -> None:
    fitness = subparsers.add_parser(
        "fitness", help="Manage workouts and lightweight nutrition tracking"
    )
    sections = fitness.add_subparsers(dest="fitness_section")

    workout = sections.add_parser("workout", help="Show a configured workout")
    workout.add_argument(
        "when", nargs="?", default="today", help="today, tomorrow, or YYYY-MM-DD"
    )
    sections.add_parser("week", help="Show this week's workout plan and progress")

    for action in ("complete", "skip"):
        past_tense = "completed" if action == "complete" else "skipped"
        parser = sections.add_parser(action, help=f"Mark a workout {past_tense}")
        parser.add_argument(
            "when", nargs="?", default="today", help="today, tomorrow, or YYYY-MM-DD"
        )
        parser.add_argument(
            "--type",
            dest="workout_type",
            help="Workout template key when that date is not configured",
        )
        parser.add_argument("--notes", default="")

    history = sections.add_parser("history", help="Show recent workout logs")
    history.add_argument("--limit", type=_positive_id, default=20)

    meals = sections.add_parser("meals", help="Show meals for a local day")
    meals.add_argument(
        "when", nargs="?", default="today", help="today, tomorrow, or YYYY-MM-DD"
    )
    protein = sections.add_parser("protein", help="Show protein progress for a day")
    protein.add_argument(
        "when", nargs="?", default="today", help="today, tomorrow, or YYYY-MM-DD"
    )

    food = sections.add_parser("food", help="Add, correct, or delete a meal")
    food_actions = food.add_subparsers(dest="fitness_action", required=True)
    food_add = food_actions.add_parser("add", help="Log a meal")
    food_add.add_argument("description")
    _add_meal_fields(food_add, include_description=False, defaults=True)

    food_update = food_actions.add_parser("update", help="Correct a meal")
    food_update.add_argument("meal_id", type=_positive_id)
    food_update.add_argument("--description")
    _add_meal_fields(food_update, include_description=False, defaults=False)

    food_delete = food_actions.add_parser("delete", help="Delete a meal")
    food_delete.add_argument("meal_id", type=_positive_id)

    log = sections.add_parser("log", help="Correct or delete a workout log")
    log_actions = log.add_subparsers(dest="fitness_action", required=True)
    log_update = log_actions.add_parser("update", help="Correct a workout log")
    log_update.add_argument("log_id", type=_positive_id)
    log_update.add_argument("--date", type=_iso_date)
    log_update.add_argument("--type", dest="workout_type")
    log_update.add_argument(
        "--status", choices=[value.value for value in WorkoutStatus]
    )
    log_update.add_argument("--notes")
    log_delete = log_actions.add_parser("delete", help="Delete a workout log")
    log_delete.add_argument("log_id", type=_positive_id)


def run_fitness_command(
    args: argparse.Namespace,
    service: PersonalOpsCommandService | None = None,
) -> int:
    try:
        if service is None:
            settings = AppSettings.from_sources()
            configure_logging(settings)
            commands = create_command_service(app_settings=settings)
        else:
            commands = service
        fitness_service = commands.fitness_service
        if fitness_service is None:
            raise ValueError("The Fitness module is disabled")
        response = _dispatch(args, commands, fitness_service)
    except (
        AuthorizationError,
        DuplicateWorkoutLogError,
        FitnessNotFoundError,
        NoWorkoutConfiguredError,
        ValueError,
        OSError,
        sqlite3.Error,
    ) as exc:
        print(f"Fitness error: {exc}", file=sys.stderr)
        return 2
    print(response.as_text())
    return 0


def _dispatch(
    args: argparse.Namespace,
    commands: PersonalOpsCommandService,
    service: FitnessApplicationService,
) -> CommandResponse:
    section = getattr(args, "fitness_section", None)
    if section is None:
        return commands.fitness()
    if section == "workout":
        return commands.workout(when=args.when)
    if section == "week":
        return commands.fitness_week()

    actor = ActorContext.local_cli()
    if section in {"complete", "skip"}:
        target = _resolve_date(args.when, service)
        operation = (
            service.complete_workout if section == "complete" else service.skip_workout
        )
        workout = operation(
            actor,
            scheduled_date=target,
            workout_type=args.workout_type,
            notes=args.notes,
        )
        rendered_action = "completed" if section == "complete" else "skipped"
        return render_workout_log_result(workout, action=rendered_action)
    if section == "history":
        return render_workout_history(
            service.workout_history(actor, limit=args.limit), limit=args.limit
        )
    if section == "meals":
        nutrition = service.daily_nutrition(actor, _resolve_date(args.when, service))
        return render_meals(nutrition)
    if section == "protein":
        nutrition = service.daily_nutrition(actor, _resolve_date(args.when, service))
        return render_protein(nutrition)
    if section == "food":
        return _dispatch_food(args, actor, service)
    if section == "log":
        return _dispatch_workout_log(args, actor, service)
    raise ValueError("Unknown Fitness command")


def _dispatch_food(
    args: argparse.Namespace,
    actor: ActorContext,
    service: FitnessApplicationService,
) -> CommandResponse:
    action = args.fitness_action
    if action == "delete":
        service.delete_meal(actor, args.meal_id)
        return CommandResponse(("**Meal deleted**", f"Removed meal #{args.meal_id}."))

    if action == "add":
        macro_values = {
            "protein_g": args.protein,
            "carbs_g": args.carbs,
            "fat_g": args.fat,
            "calories": args.calories,
        }
        common = {
            "description": args.description,
            "meal_type": args.meal_type,
            "notes": args.notes,
        }
        if any(value is not None for value in macro_values.values()):
            meal = service.log_manual_meal(actor, **common, **macro_values)
        else:
            meal = service.log_meal(actor, **common)
        nutrition = service.daily_nutrition(actor)
        return render_meal_logged(meal, nutrition)

    changes = {
        key: value
        for key, value in {
            "description": args.description,
            "meal_type": args.meal_type,
            "protein_g": args.protein,
            "carbs_g": args.carbs,
            "fat_g": args.fat,
            "calories": args.calories,
            "notes": args.notes,
        }.items()
        if value is not None
    }
    meal = service.update_meal(actor, args.meal_id, **changes)
    return render_meal_result(meal, action="updated")


def _dispatch_workout_log(
    args: argparse.Namespace,
    actor: ActorContext,
    service: FitnessApplicationService,
) -> CommandResponse:
    if args.fitness_action == "delete":
        service.delete_workout_log(actor, args.log_id)
        return CommandResponse(
            ("**Workout log deleted**", f"Removed workout log #{args.log_id}.")
        )
    changes = {
        key: value
        for key, value in {
            "scheduled_date": args.date,
            "workout_type": args.workout_type,
            "status": args.status,
            "notes": args.notes,
        }.items()
        if value is not None
    }
    workout = service.update_workout_log(actor, args.log_id, **changes)
    return render_workout_log_result(workout, action="updated")


def _add_meal_fields(
    parser: argparse.ArgumentParser,
    *,
    include_description: bool,
    defaults: bool,
) -> None:
    if include_description:
        parser.add_argument("--description")
    text_default = "" if defaults else None
    parser.add_argument("--meal-type", default=text_default)
    parser.add_argument("--protein", type=_nonnegative_number)
    parser.add_argument("--carbs", type=_nonnegative_number)
    parser.add_argument("--fat", type=_nonnegative_number)
    parser.add_argument("--calories", type=_nonnegative_number)
    parser.add_argument("--notes", default=text_default)


def _resolve_date(value: str, service: FitnessApplicationService) -> date:
    normalized = value.strip().casefold()
    today = service.current_time().date()
    if normalized == "today":
        return today
    if normalized == "tomorrow":
        return today + timedelta(days=1)
    try:
        return date.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError("Date must be today, tomorrow, or YYYY-MM-DD") from exc


def _iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Expected date in YYYY-MM-DD format") from exc


def _positive_id(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("Value must be a positive integer")
    return parsed


def _nonnegative_number(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed) or parsed < 0:
        raise argparse.ArgumentTypeError("Value must be a finite nonnegative number")
    return parsed


__all__ = ["FITNESS_COMMANDS", "register_fitness_commands", "run_fitness_command"]
