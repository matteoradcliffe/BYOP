"""Local-first Fitness and nutrition domain foundation."""

from .config import (
    ExerciseDefinition,
    FitnessConfig,
    FitnessProfile,
    ReferenceFood,
    WorkoutDefinition,
    load_fitness_config,
)
from .estimator import NutritionEstimate, NutritionEstimator, SimpleNutritionEstimator
from .models import (
    ConfidenceLevel,
    DuplicateWorkoutLogError,
    EstimationMethod,
    Meal,
    WorkoutLog,
    WorkoutStatus,
)
from .repository import FitnessRepository

__all__ = [
    "ConfidenceLevel",
    "DuplicateWorkoutLogError",
    "EstimationMethod",
    "ExerciseDefinition",
    "FitnessConfig",
    "FitnessProfile",
    "FitnessRepository",
    "Meal",
    "NutritionEstimate",
    "NutritionEstimator",
    "ReferenceFood",
    "SimpleNutritionEstimator",
    "WorkoutDefinition",
    "WorkoutLog",
    "WorkoutStatus",
    "load_fitness_config",
]
