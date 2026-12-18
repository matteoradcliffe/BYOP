from dataclasses import dataclass
from datetime import date

from app.application.budget import BudgetStore, PaydayPlan


@dataclass(frozen=True, slots=True)
class PaydayEstimate:
    plan: PaydayPlan
    today: date

    @property
    def active(self) -> bool:
        return self.plan.start <= self.today < self.plan.payday

    @property
    def days_left(self) -> int:
        # Today counts as a spending day. Payday starts the next period.
        return (self.plan.payday - self.today).days if self.active else 0

    @property
    def balance_cents(self) -> int:
        return self.plan.balance_cents + self.plan.change_cents

    @property
    def available_cents(self) -> int:
        return (
            self.balance_cents - self.plan.bills_cents
            - self.plan.future_expenses_cents - self.plan.reserve_cents
        )

    @property
    def daily_cents(self) -> int:
        return max(0, self.available_cents) // self.days_left if self.active else 0


def payday_estimate(store: BudgetStore, today: date) -> PaydayEstimate | None:
    plan = store.payday_plan(today)
    return PaydayEstimate(plan, today) if plan else None
