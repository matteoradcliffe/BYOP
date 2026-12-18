from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .config import FitnessConfig, ReferenceFood, normalize_unit
from .models import ConfidenceLevel, EstimationMethod


_SEGMENT_SEPARATOR = re.compile(r"\s*(?:,|;|\+|\n|\band\b)\s*")
_QUANTITY = re.compile(
    r"^\s*(?P<amount>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>ounces?|oz|grams?|g|pounds?|lbs?|lb|cups?|scoops?|"
    r"slices?|items?)?\b",
    re.IGNORECASE,
)
_RESIDUAL_FILLER_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "cup",
        "cups",
        "g",
        "gram",
        "grams",
        "item",
        "items",
        "lb",
        "lbs",
        "of",
        "ounce",
        "ounces",
        "oz",
        "plus",
        "pound",
        "pounds",
        "scoop",
        "scoops",
        "slice",
        "slices",
        "the",
        "with",
    }
)


@dataclass(frozen=True, slots=True)
class NutritionEstimate:
    calories: float | None
    protein_g: float | None
    carbs_g: float | None
    fat_g: float | None
    confidence: ConfidenceLevel
    reason: str
    estimation_method: EstimationMethod = EstimationMethod.SIMPLE_ESTIMATE
    recognized_foods: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for field_name in ("calories", "protein_g", "carbs_g", "fat_g"):
            value = getattr(self, field_name)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or value < 0
            ):
                raise ValueError(f"{field_name} must be a finite non-negative value")
        if not isinstance(self.confidence, ConfidenceLevel):
            object.__setattr__(self, "confidence", ConfidenceLevel(self.confidence))
        if not isinstance(self.estimation_method, EstimationMethod):
            object.__setattr__(
                self,
                "estimation_method",
                EstimationMethod(self.estimation_method),
            )
        if not self.reason.strip():
            raise ValueError("Nutrition estimates require a reason")
        object.__setattr__(self, "reason", self.reason.strip())
        object.__setattr__(self, "recognized_foods", tuple(self.recognized_foods))


@runtime_checkable
class NutritionEstimator(Protocol):
    """Replaceable, infrastructure-independent nutrition estimation boundary."""

    def estimate(self, description: str) -> NutritionEstimate:
        ...


@dataclass(frozen=True, slots=True)
class _FoodMatch:
    food: ReferenceFood
    start: int
    end: int


class SimpleNutritionEstimator:
    """Small deterministic estimator backed only by configured reference foods."""

    def __init__(
        self, reference_foods: Mapping[str, ReferenceFood] | FitnessConfig
    ) -> None:
        foods = (
            reference_foods.reference_foods
            if isinstance(reference_foods, FitnessConfig)
            else reference_foods
        )
        if not foods:
            raise ValueError("SimpleNutritionEstimator requires reference foods")
        self._foods = tuple(foods.values())
        alias_entries: list[tuple[str, ReferenceFood]] = []
        for food in self._foods:
            for alias in food.aliases:
                alias_entries.append((alias, food))
        self._aliases = tuple(
            sorted(alias_entries, key=lambda entry: (-len(entry[0]), entry[0]))
        )

    def estimate(self, description: str) -> NutritionEstimate:
        normalized = _normalize_description(description)
        if not normalized:
            return _unknown_estimate("No food description was provided.")

        totals = {"calories": 0.0, "protein_g": 0.0, "carbs_g": 0.0, "fat_g": 0.0}
        recognized: list[str] = []
        explicit_count = 0
        unsupported_quantity = False
        unmatched_segments = 0

        for segment in filter(None, _SEGMENT_SEPARATOR.split(normalized)):
            matches = self._matches(segment)
            if not matches:
                if re.search(r"[a-z]", segment):
                    unmatched_segments += 1
                continue
            if _has_unmatched_content(segment, matches):
                unmatched_segments += 1
            quantity = _parse_quantity(segment) if len(matches) == 1 else None
            for match in matches:
                multiplier = 1.0
                if quantity is not None:
                    amount, raw_unit = quantity
                    unit = raw_unit
                    if unit is None and match.food.reference_unit in {
                        "item",
                        "slice",
                        "scoop",
                    }:
                        unit = match.food.reference_unit
                    if unit is not None:
                        try:
                            configured = match.food.multiplier_for(amount, unit)
                        except ValueError:
                            configured = None
                        if configured is not None:
                            multiplier = configured
                            explicit_count += 1
                        else:
                            unsupported_quantity = True
                    else:
                        unsupported_quantity = True

                totals["calories"] += match.food.calories * multiplier
                totals["protein_g"] += match.food.protein_g * multiplier
                totals["carbs_g"] += match.food.carbs_g * multiplier
                totals["fat_g"] += match.food.fat_g * multiplier
                recognized.append(match.food.display_name)

        if not recognized:
            return _unknown_estimate(
                "No foods matched the small local reference set; macros were left unknown."
            )

        unique_foods = tuple(dict.fromkeys(recognized))
        if unmatched_segments:
            confidence = ConfidenceLevel.LOW
            reason = (
                "Some ingredients did not match the small local reference set and were "
                "omitted from the estimate."
            )
        elif explicit_count == len(recognized) and not unsupported_quantity:
            confidence = ConfidenceLevel.MEDIUM
            reason = (
                "All recognized foods included supported quantities; values still use "
                "generic approximate reference nutrition."
            )
        elif explicit_count or unsupported_quantity:
            confidence = ConfidenceLevel.LOW
            reason = (
                "Some recognized foods lacked a supported quantity; one reference serving "
                "was assumed for those foods."
            )
        else:
            confidence = ConfidenceLevel.LOW
            reason = (
                "Portion sizes were not provided; one approximate reference serving was "
                "assumed for each recognized food."
            )
        return NutritionEstimate(
            calories=round(totals["calories"], 1),
            protein_g=round(totals["protein_g"], 1),
            carbs_g=round(totals["carbs_g"], 1),
            fat_g=round(totals["fat_g"], 1),
            confidence=confidence,
            reason=reason,
            recognized_foods=unique_foods,
        )

    def _matches(self, segment: str) -> tuple[_FoodMatch, ...]:
        candidates: list[_FoodMatch] = []
        occupied: list[tuple[int, int]] = []
        seen_foods: set[str] = set()
        for alias, food in self._aliases:
            if food.key in seen_foods:
                continue
            pattern = re.compile(
                rf"(?<![a-z0-9]){re.escape(alias).replace(r'\ ', r'\s+')}"
                rf"(?![a-z0-9])"
            )
            match = pattern.search(segment)
            if match is None or any(
                match.start() < end and match.end() > start for start, end in occupied
            ):
                continue
            candidates.append(_FoodMatch(food, match.start(), match.end()))
            occupied.append((match.start(), match.end()))
            seen_foods.add(food.key)
        return tuple(sorted(candidates, key=lambda item: item.start))


def _parse_quantity(segment: str) -> tuple[float, str | None] | None:
    match = _QUANTITY.match(segment)
    if match is None:
        return None
    amount = float(match.group("amount"))
    if not math.isfinite(amount) or amount <= 0:
        return None
    raw_unit = match.group("unit")
    if raw_unit is None:
        return amount, None
    return amount, normalize_unit(raw_unit)


def _normalize_description(value: str) -> str:
    return " ".join(value.strip().casefold().replace("-", " ").split())


def _has_unmatched_content(
    segment: str, matches: tuple[_FoodMatch, ...]
) -> bool:
    residual = list(segment)
    for match in matches:
        residual[match.start : match.end] = " " * (match.end - match.start)
    text = re.sub(r"\d+(?:\.\d+)?", " ", "".join(residual))
    words = re.findall(r"[a-z]+", text)
    return any(word not in _RESIDUAL_FILLER_WORDS for word in words)


def _unknown_estimate(reason: str) -> NutritionEstimate:
    return NutritionEstimate(
        calories=None,
        protein_g=None,
        carbs_g=None,
        fat_g=None,
        confidence=ConfidenceLevel.LOW,
        reason=reason,
    )


__all__ = [
    "NutritionEstimate",
    "NutritionEstimator",
    "SimpleNutritionEstimator",
]
