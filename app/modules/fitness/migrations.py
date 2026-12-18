from __future__ import annotations

import sqlite3

from app.core.migrations import Migration


def _create_fitness_core_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS fitness_workout_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workout_type TEXT NOT NULL,
            scheduled_date TEXT NOT NULL UNIQUE,
            completed_at TEXT,
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed', 'skipped')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (
                (status = 'completed' AND completed_at IS NOT NULL)
                OR (status != 'completed' AND completed_at IS NULL)
            )
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS fitness_meals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            logged_at TEXT NOT NULL,
            meal_type TEXT,
            description TEXT NOT NULL,
            estimated_calories REAL
                CHECK (estimated_calories IS NULL OR estimated_calories >= 0),
            estimated_protein_g REAL
                CHECK (estimated_protein_g IS NULL OR estimated_protein_g >= 0),
            estimated_carbs_g REAL
                CHECK (estimated_carbs_g IS NULL OR estimated_carbs_g >= 0),
            estimated_fat_g REAL
                CHECK (estimated_fat_g IS NULL OR estimated_fat_g >= 0),
            estimation_method TEXT NOT NULL
                CHECK (estimation_method IN (
                    'manual', 'simple_estimate', 'future_external_source'
                )),
            confidence TEXT NOT NULL
                CHECK (confidence IN ('high', 'medium', 'low')),
            estimation_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_fitness_workout_logs_date_status
        ON fitness_workout_logs(scheduled_date, status)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_fitness_meals_logged_at
        ON fitness_meals(logged_at)
        """
    )


FITNESS_CORE_MIGRATION = Migration(3, "fitness_core", _create_fitness_core_schema)
FITNESS_MIGRATIONS = (FITNESS_CORE_MIGRATION,)


__all__ = ["FITNESS_CORE_MIGRATION", "FITNESS_MIGRATIONS"]
