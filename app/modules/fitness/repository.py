from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime

from app.core.database import SQLiteDatabase

from .models import DuplicateWorkoutLogError, Meal, WorkoutLog


class FitnessRepository(SQLiteDatabase):
    """SQLite persistence owned exclusively by the Fitness module."""

    def create_workout_log(self, workout: WorkoutLog) -> WorkoutLog:
        if workout.id is not None:
            raise ValueError("A new workout log cannot already have an ID")
        try:
            with self.connect() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO fitness_workout_logs (
                        workout_type, scheduled_date, completed_at, status, notes,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    self._workout_values(workout),
                )
                return replace(workout, id=int(cursor.lastrowid))
        except sqlite3.IntegrityError as exc:
            self._raise_workout_integrity_error(exc, workout.scheduled_date)
            raise

    def get_workout_log(self, workout_log_id: int) -> WorkoutLog | None:
        _positive_id(workout_log_id)
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM fitness_workout_logs WHERE id = ?",
                (workout_log_id,),
            ).fetchone()
        return None if row is None else self._row_to_workout(row)

    def get_workout_log_for_date(
        self, scheduled_date: date
    ) -> WorkoutLog | None:
        day = _date_value(scheduled_date, "scheduled_date")
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM fitness_workout_logs WHERE scheduled_date = ?",
                (day.isoformat(),),
            ).fetchone()
        return None if row is None else self._row_to_workout(row)

    def update_workout_log(self, workout: WorkoutLog) -> WorkoutLog | None:
        if workout.id is None:
            raise ValueError("Cannot update a workout log without an ID")
        try:
            with self.connect() as connection:
                cursor = connection.execute(
                    """
                    UPDATE fitness_workout_logs SET
                        workout_type = ?, scheduled_date = ?, completed_at = ?,
                        status = ?, notes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        workout.workout_type,
                        workout.scheduled_date.isoformat(),
                        _datetime_or_none(workout.completed_at),
                        workout.status.value,
                        workout.notes,
                        workout.updated_at.isoformat(),
                        workout.id,
                    ),
                )
            return workout if cursor.rowcount == 1 else None
        except sqlite3.IntegrityError as exc:
            self._raise_workout_integrity_error(exc, workout.scheduled_date)
            raise

    def delete_workout_log(self, workout_log_id: int) -> bool:
        _positive_id(workout_log_id)
        with self.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM fitness_workout_logs WHERE id = ?", (workout_log_id,)
            )
        return cursor.rowcount == 1

    def list_workout_logs(
        self,
        start_date: date | None = None,
        end_date: date | None = None,
        *,
        limit: int | None = 500,
        newest_first: bool = False,
    ) -> list[WorkoutLog]:
        clauses: list[str] = []
        parameters: list[object] = []
        start = (
            None if start_date is None else _date_value(start_date, "start_date")
        )
        end = None if end_date is None else _date_value(end_date, "end_date")
        if start is not None and end is not None and end < start:
            raise ValueError("end_date cannot be before start_date")
        if start is not None:
            clauses.append("scheduled_date >= ?")
            parameters.append(start.isoformat())
        if end is not None:
            clauses.append("scheduled_date <= ?")
            parameters.append(end.isoformat())
        if not isinstance(newest_first, bool):
            raise ValueError("newest_first must be true or false")
        direction = "DESC" if newest_first else "ASC"
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        parameters.append(_limit(limit))
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM fitness_workout_logs
                {where}
                ORDER BY scheduled_date {direction}, id {direction}
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [self._row_to_workout(row) for row in rows]

    def create_meal(self, meal: Meal) -> Meal:
        if meal.id is not None:
            raise ValueError("A new meal cannot already have an ID")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO fitness_meals (
                    logged_at, meal_type, description, estimated_calories,
                    estimated_protein_g, estimated_carbs_g, estimated_fat_g,
                    estimation_method, confidence, estimation_reason, notes,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._meal_values(meal),
            )
            return replace(meal, id=int(cursor.lastrowid))

    def get_meal(self, meal_id: int) -> Meal | None:
        _positive_id(meal_id)
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM fitness_meals WHERE id = ?", (meal_id,)
            ).fetchone()
        return None if row is None else self._row_to_meal(row)

    def update_meal(self, meal: Meal) -> Meal | None:
        if meal.id is None:
            raise ValueError("Cannot update a meal without an ID")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE fitness_meals SET
                    logged_at = ?, meal_type = ?, description = ?,
                    estimated_calories = ?, estimated_protein_g = ?,
                    estimated_carbs_g = ?, estimated_fat_g = ?,
                    estimation_method = ?, confidence = ?,
                    estimation_reason = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (*self._meal_values(meal)[:11], meal.updated_at.isoformat(), meal.id),
            )
        return meal if cursor.rowcount == 1 else None

    def delete_meal(self, meal_id: int) -> bool:
        _positive_id(meal_id)
        with self.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM fitness_meals WHERE id = ?", (meal_id,)
            )
        return cursor.rowcount == 1

    def list_meals(
        self,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        *,
        limit: int | None = 500,
    ) -> list[Meal]:
        clauses: list[str] = []
        parameters: list[object] = []
        start = None if start_at is None else _as_utc(start_at, "start_at")
        end = None if end_at is None else _as_utc(end_at, "end_at")
        if start is not None and end is not None and end <= start:
            raise ValueError("end_at must be after start_at")
        if start is not None:
            clauses.append("logged_at >= ?")
            parameters.append(start.isoformat())
        if end is not None:
            clauses.append("logged_at < ?")
            parameters.append(end.isoformat())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        parameters.append(_limit(limit))
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM fitness_meals
                {where}
                ORDER BY logged_at ASC, id ASC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [self._row_to_meal(row) for row in rows]

    @staticmethod
    def _workout_values(workout: WorkoutLog) -> tuple[object, ...]:
        return (
            workout.workout_type,
            workout.scheduled_date.isoformat(),
            _datetime_or_none(workout.completed_at),
            workout.status.value,
            workout.notes,
            workout.created_at.isoformat(),
            workout.updated_at.isoformat(),
        )

    @staticmethod
    def _meal_values(meal: Meal) -> tuple[object, ...]:
        return (
            meal.logged_at.isoformat(),
            meal.meal_type,
            meal.description,
            meal.estimated_calories,
            meal.estimated_protein_g,
            meal.estimated_carbs_g,
            meal.estimated_fat_g,
            meal.estimation_method.value,
            meal.confidence.value,
            meal.estimation_reason,
            meal.notes,
            meal.created_at.isoformat(),
            meal.updated_at.isoformat(),
        )

    @staticmethod
    def _row_to_workout(row: sqlite3.Row) -> WorkoutLog:
        return WorkoutLog(
            id=row["id"],
            workout_type=row["workout_type"],
            scheduled_date=date.fromisoformat(row["scheduled_date"]),
            completed_at=(
                None
                if row["completed_at"] is None
                else datetime.fromisoformat(row["completed_at"])
            ),
            status=row["status"],
            notes=row["notes"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_meal(row: sqlite3.Row) -> Meal:
        return Meal(
            id=row["id"],
            logged_at=datetime.fromisoformat(row["logged_at"]),
            meal_type=row["meal_type"],
            description=row["description"],
            estimated_calories=row["estimated_calories"],
            estimated_protein_g=row["estimated_protein_g"],
            estimated_carbs_g=row["estimated_carbs_g"],
            estimated_fat_g=row["estimated_fat_g"],
            estimation_method=row["estimation_method"],
            confidence=row["confidence"],
            estimation_reason=row["estimation_reason"],
            notes=row["notes"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _raise_workout_integrity_error(
        error: sqlite3.IntegrityError, scheduled_date: date
    ) -> None:
        if "scheduled_date" in str(error).casefold() or "unique" in str(error).casefold():
            raise DuplicateWorkoutLogError(
                f"A workout log already exists for {scheduled_date.isoformat()}"
            ) from error


def _positive_id(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("IDs must be positive integers")
    return value


def _date_value(value: date, field_name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{field_name} must be a date")
    return value


def _as_utc(value: datetime, field_name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return value.astimezone(UTC)


def _datetime_or_none(value: datetime | None) -> str | None:
    return None if value is None else _as_utc(value, "datetime").isoformat()


def _limit(value: int | None) -> int:
    if value is None:
        return 1000
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("limit must be a positive integer")
    return min(value, 1000)


__all__ = ["DuplicateWorkoutLogError", "FitnessRepository"]
