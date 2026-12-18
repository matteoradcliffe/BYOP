from __future__ import annotations

from calendar import monthrange
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import date
from hashlib import sha256
from heapq import merge
from itertools import islice
from pathlib import Path
import sqlite3
from unicodedata import normalize

from app.application.profile import private_profile_path


MAX_AMOUNT_CENTS = 99_999_999_999
MAX_TITLE_LENGTH = 120
MAX_CATEGORY_LENGTH = 60
_PAYDAY_BILL_LIMIT = 100
DEFAULT_CATEGORIES = ("Housing", "Groceries", "Eating out", "Transport", "Bills", "Savings", "Other")


class PaydayConflict(Exception):
    """A cash estimate changed while its edit form was open."""


def private_budget_path() -> Path:
    return private_profile_path().parent.parent / "budget" / "budget.sqlite3"


@dataclass(frozen=True, slots=True)
class BudgetCategory:
    id: int
    name: str
    limit_cents: int | None
    spent_cents: int

    @property
    def remaining_cents(self) -> int | None:
        return None if self.limit_cents is None else self.limit_cents - self.spent_cents


@dataclass(frozen=True, slots=True)
class BudgetTransaction:
    id: int
    kind: str
    title: str
    amount_cents: int
    entry_date: str
    category_id: int | None
    category_name: str | None
    bill_id: int | None
    bill_month: str | None


@dataclass(frozen=True, slots=True)
class BudgetBill:
    id: int
    title: str
    due_date: str
    amount_cents: int
    category_id: int
    category_name: str
    recurring: bool
    paid_on: str | None


@dataclass(frozen=True, slots=True)
class PaydayPlan:
    """A cash snapshot with current ledger changes and bills outstanding before payday."""

    start: date
    payday: date
    balance_cents: int
    reserve_cents: int
    change_cents: int
    future_expenses_cents: int
    bills: tuple[BudgetBill, ...]  # Earliest occurrences, capped for display.
    bills_cents: int
    bill_count: int


@dataclass(frozen=True, slots=True)
class BudgetGoal:
    id: int
    title: str
    target_cents: int
    saved_cents: int


@dataclass(frozen=True, slots=True)
class BudgetMonth:
    planned_income_cents: int
    received_cents: int
    spent_cents: int
    due_cents: int
    categories: tuple[BudgetCategory, ...]
    transactions: tuple[BudgetTransaction, ...]
    bills: tuple[BudgetBill, ...]
    goals: tuple[BudgetGoal, ...]


_SCHEMA = (
    """
    CREATE TABLE categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        name_key TEXT NOT NULL UNIQUE
    )
    """,
    """
    CREATE TABLE monthly_income (
        month TEXT PRIMARY KEY,
        planned_cents INTEGER NOT NULL CHECK (planned_cents >= 0)
    )
    """,
    """
    CREATE TABLE category_limits (
        month TEXT NOT NULL,
        category_id INTEGER NOT NULL REFERENCES categories(id),
        limit_cents INTEGER NOT NULL CHECK (limit_cents >= 0),
        PRIMARY KEY (month, category_id)
    )
    """,
    """
    CREATE TABLE bills (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        category_id INTEGER NOT NULL REFERENCES categories(id),
        amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
        due_date TEXT NOT NULL,
        recurring INTEGER NOT NULL CHECK (recurring IN (0, 1))
    )
    """,
    """
    CREATE TABLE transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL CHECK (kind IN ('income', 'expense')),
        title TEXT NOT NULL,
        amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
        entry_date TEXT NOT NULL,
        category_id INTEGER REFERENCES categories(id),
        bill_id INTEGER REFERENCES bills(id),
        bill_month TEXT,
        UNIQUE (bill_id, bill_month),
        CHECK ((kind = 'income' AND category_id IS NULL) OR (kind = 'expense' AND category_id IS NOT NULL)),
        CHECK ((bill_id IS NULL AND bill_month IS NULL)
            OR (kind = 'expense' AND bill_id IS NOT NULL AND bill_month IS NOT NULL))
    )
    """,
    "CREATE INDEX transactions_by_date ON transactions (entry_date, id)",
    """
    CREATE TABLE goals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        target_cents INTEGER NOT NULL CHECK (target_cents > 0),
        saved_cents INTEGER NOT NULL CHECK (saved_cents >= 0)
    )
    """,
)


class BudgetStore:
    """Owner's monthly plans, cash ledger, bills, and savings in a separate database."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _connection(self, *, write: bool = False):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=15)) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA secure_delete = ON")
            self._initialize(connection)
            with connection:
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield connection

    @staticmethod
    def _initialize(connection: sqlite3.Connection) -> None:
        if connection.execute("PRAGMA user_version").fetchone()[0] >= 2:
            return
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in _SCHEMA:
                    connection.execute(statement)
                connection.executemany(
                    "INSERT INTO categories (name, name_key) VALUES (?, ?)",
                    ((name, _category_key(name)) for name in DEFAULT_CATEGORIES),
                )
            if version < 2:
                connection.execute(
                    """
                    CREATE TABLE payday_plan (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        start TEXT NOT NULL,
                        payday TEXT NOT NULL CHECK (payday > start),
                        balance_cents INTEGER NOT NULL,
                        reserve_cents INTEGER NOT NULL CHECK (reserve_cents >= 0),
                        start_net_cents INTEGER NOT NULL
                    )
                    """
                )
                connection.execute("PRAGMA user_version = 2")

    def save_payday_plan(
        self, today: date, payday: date, balance_cents: int, reserve_cents: int, *, revision: str | None = None,
    ) -> None:
        if type(today) is not date or type(payday) is not date or not 1 <= (payday - today).days <= 366:
            raise ValueError("Choose a payday in the next 366 days, starting tomorrow.")
        if type(balance_cents) is not int or abs(balance_cents) > MAX_AMOUNT_CENTS:
            raise ValueError("Enter a balance between -$999,999,999.99 and $999,999,999.99.")
        _validate_amount(reserve_cents, minimum=0)
        with self._connection(write=True) as connection:
            if revision is not None and _payday_snapshot(connection, today)[1] != revision:
                raise PaydayConflict
            # The entered balance already reflects everything recorded today at this instant.
            start_net = _ledger_net(connection, today, today)
            connection.execute(
                """
                INSERT OR REPLACE INTO payday_plan
                    (id, start, payday, balance_cents, reserve_cents, start_net_cents)
                VALUES (1, ?, ?, ?, ?, ?)
                """,
                (today.isoformat(), payday.isoformat(), balance_cents, reserve_cents, start_net),
            )

    def clear_payday_plan(self, *, today: date | None = None, revision: str | None = None) -> None:
        if self.path.is_file():
            with self._connection(write=True) as connection:
                if revision is not None and (today is None or _payday_snapshot(connection, today)[1] != revision):
                    raise PaydayConflict
                connection.execute("DELETE FROM payday_plan")

    def payday_plan(self, today: date) -> PaydayPlan | None:
        return self.payday_snapshot(today)[0]

    def payday_snapshot(self, today: date) -> tuple[PaydayPlan | None, str]:
        """Read the snapshot, ledger and bills in one transaction without initializing a budget."""
        if not self.path.is_file():
            return None, _payday_revision(today, None, 0)
        with closing(sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)) as connection, connection:
            connection.execute("BEGIN")
            if not connection.execute("SELECT 1 FROM sqlite_schema WHERE name = 'payday_plan'").fetchone():
                # A legacy budget already has a ledger. Match the revision the first
                # save will calculate after adding the empty payday table.
                has_ledger = connection.execute("SELECT 1 FROM sqlite_schema WHERE name = 'transactions'").fetchone()
                return None, _payday_revision(today, None, _ledger_net(connection, today, today) if has_ledger else 0)
            return _payday_snapshot(connection, today)

    def daily_expenses(self, start: date, end: date) -> dict[date, int]:
        """Read posted expenses over inclusive calendar dates without opening the setup path."""
        if not self.path.is_file():
            return {}
        with closing(sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)) as connection:
            if not connection.execute("SELECT 1 FROM sqlite_schema WHERE name = 'transactions'").fetchone():
                return {}
            rows = connection.execute(
                """
                SELECT entry_date, SUM(amount_cents) FROM transactions
                WHERE kind = 'expense' AND entry_date BETWEEN ? AND ?
                GROUP BY entry_date
                """,
                (start.isoformat(), end.isoformat()),
            )
            return {date.fromisoformat(day): total for day, total in rows}

    def month_view(self, month: str) -> BudgetMonth:
        selected = _validate_month(month)
        last_day = monthrange(selected.year, selected.month)[1]
        with self._connection() as connection:
            income = connection.execute(
                "SELECT planned_cents FROM monthly_income WHERE month = ?", (month,)
            ).fetchone()
            transactions = tuple(
                BudgetTransaction(*row)
                for row in connection.execute(
                    """
                    SELECT t.id, t.kind, t.title, t.amount_cents, t.entry_date, t.category_id, c.name,
                           t.bill_id, t.bill_month
                    FROM transactions AS t LEFT JOIN categories AS c ON c.id = t.category_id
                    WHERE t.entry_date BETWEEN ? AND ?
                    ORDER BY t.entry_date DESC, t.id DESC
                    """,
                    (f"{month}-01", f"{month}-{last_day:02d}"),
                )
            )
            spent_by_category: dict[int, int] = {}
            received = 0
            for item in transactions:
                if item.category_id is None:
                    received += item.amount_cents
                else:
                    spent_by_category[item.category_id] = spent_by_category.get(item.category_id, 0) + item.amount_cents

            categories = tuple(
                BudgetCategory(category_id, name, limit, spent_by_category.get(category_id, 0))
                for category_id, name, limit in connection.execute(
                    """
                    SELECT c.id, c.name, l.limit_cents FROM categories AS c
                    LEFT JOIN category_limits AS l ON l.category_id = c.id AND l.month = ? ORDER BY c.id
                    """,
                    (month,),
                )
            )
            bills = _bills_for_month(connection, month, last_day)
            goals = tuple(
                BudgetGoal(*row)
                for row in connection.execute("SELECT id, title, target_cents, saved_cents FROM goals ORDER BY id")
            )
        return BudgetMonth(
            income[0] if income else 0, received, sum(spent_by_category.values()),
            sum(bill.amount_cents for bill in bills if bill.paid_on is None), categories, transactions, bills, goals,
        )

    def set_income_plan(self, month: str, cents: int) -> None:
        _validate_month(month)
        _validate_amount(cents, minimum=0)
        with self._connection(write=True) as connection:
            connection.execute(
                """
                INSERT INTO monthly_income (month, planned_cents) VALUES (?, ?)
                ON CONFLICT (month) DO UPDATE SET planned_cents = excluded.planned_cents
                """,
                (month, cents),
            )

    def add_category(self, name: str) -> int:
        name = _clean_text(name, "category name", MAX_CATEGORY_LENGTH)
        with self._connection(write=True) as connection:
            try:
                cursor = connection.execute(
                    "INSERT INTO categories (name, name_key) VALUES (?, ?)", (name, _category_key(name))
                )
            except sqlite3.IntegrityError:
                raise ValueError("A category with that name already exists.") from None
            return cursor.lastrowid

    def rename_category(self, category_id: int, name: str) -> None:
        name = _clean_text(name, "category name", MAX_CATEGORY_LENGTH)
        _validate_id(category_id, "category")
        with self._connection(write=True) as connection:
            try:
                cursor = connection.execute(
                    "UPDATE categories SET name = ?, name_key = ? WHERE id = ?",
                    (name, _category_key(name), category_id),
                )
            except sqlite3.IntegrityError:
                raise ValueError("A category with that name already exists.") from None
            if cursor.rowcount == 0:
                raise LookupError("Budget category was not found.")

    def set_limit(self, month: str, category_id: int, cents: int | None) -> None:
        _validate_month(month)
        _validate_id(category_id, "category")
        if cents is not None:
            _validate_amount(cents, minimum=0)
        with self._connection(write=True) as connection:
            _require_category(connection, category_id)
            if cents is None:
                connection.execute(
                    "DELETE FROM category_limits WHERE month = ? AND category_id = ?", (month, category_id)
                )
            else:
                connection.execute(
                    """
                    INSERT INTO category_limits (month, category_id, limit_cents) VALUES (?, ?, ?)
                    ON CONFLICT (month, category_id) DO UPDATE SET limit_cents = excluded.limit_cents
                    """,
                    (month, category_id, cents),
                )

    def copy_limits(self, source_month: str, destination_month: str) -> int:
        _validate_month(source_month)
        _validate_month(destination_month)
        with self._connection(write=True) as connection:
            cursor = connection.execute(
                """
                INSERT INTO category_limits (month, category_id, limit_cents)
                SELECT ?, category_id, limit_cents FROM category_limits WHERE month = ?
                ON CONFLICT (month, category_id) DO NOTHING
                """,
                (destination_month, source_month),
            )
            return cursor.rowcount

    def record_transaction(
        self, kind: str, title: str, amount_cents: int, entry_date: str, category_id: int | None = None
    ) -> int:
        values = _transaction_values(kind, title, amount_cents, entry_date, category_id)
        with self._connection(write=True) as connection:
            if values[4] is not None:
                _require_category(connection, values[4])
            cursor = connection.execute(
                "INSERT INTO transactions (kind, title, amount_cents, entry_date, category_id) VALUES (?, ?, ?, ?, ?)",
                values,
            )
            return cursor.lastrowid

    def edit_transaction(
        self, transaction_id: int, kind: str, title: str, amount_cents: int, entry_date: str,
        category_id: int | None = None,
    ) -> None:
        _validate_id(transaction_id, "transaction")
        values = _transaction_values(kind, title, amount_cents, entry_date, category_id)
        with self._connection(write=True) as connection:
            _require_manual_transaction(connection, transaction_id)
            if values[4] is not None:
                _require_category(connection, values[4])
            connection.execute(
                "UPDATE transactions SET kind = ?, title = ?, amount_cents = ?, entry_date = ?, category_id = ? WHERE id = ?",
                (*values, transaction_id),
            )

    def delete_transaction(self, transaction_id: int) -> None:
        _validate_id(transaction_id, "transaction")
        with self._connection(write=True) as connection:
            _require_manual_transaction(connection, transaction_id)
            connection.execute("DELETE FROM transactions WHERE id = ?", (transaction_id,))

    def add_bill(self, title: str, category_id: int, amount_cents: int, due_date: str, recurring: bool) -> int:
        title = _clean_text(title, "bill name", MAX_TITLE_LENGTH)
        _validate_id(category_id, "category")
        _validate_amount(amount_cents, minimum=1)
        _validate_date(due_date)
        if not isinstance(recurring, bool):
            raise ValueError("Choose whether the bill repeats monthly.")
        with self._connection(write=True) as connection:
            _require_category(connection, category_id)
            cursor = connection.execute(
                "INSERT INTO bills (title, category_id, amount_cents, due_date, recurring) VALUES (?, ?, ?, ?, ?)",
                (title, category_id, amount_cents, due_date, recurring),
            )
            return cursor.lastrowid

    def set_bill_paid(self, bill_id: int, month: str, paid_on: str | None) -> None:
        _validate_id(bill_id, "bill")
        _validate_month(month)
        if paid_on is not None:
            _validate_date(paid_on)

        with self._connection(write=True) as connection:
            bill = connection.execute(
                "SELECT title, category_id, amount_cents, due_date, recurring FROM bills WHERE id = ?", (bill_id,)
            ).fetchone()
            if bill is None:
                raise LookupError("Budget bill was not found.")
            title, category_id, amount, due_date, recurring = bill
            if month < due_date[:7] or (not recurring and month != due_date[:7]):
                raise ValueError("This bill is not scheduled in the selected month.")
            if paid_on is None:
                connection.execute(
                    "DELETE FROM transactions WHERE bill_id = ? AND bill_month = ?", (bill_id, month)
                )
            else:
                # The due month identifies the bill occurrence. The paid date determines cash reporting.
                connection.execute(
                    """
                    INSERT INTO transactions (kind, title, amount_cents, entry_date, category_id, bill_id, bill_month)
                    VALUES ('expense', ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (bill_id, bill_month) DO UPDATE SET entry_date = excluded.entry_date
                    """,
                    (title, amount, paid_on, category_id, bill_id, month),
                )

    def delete_bill(self, bill_id: int) -> None:
        _validate_id(bill_id, "bill")
        with self._connection(write=True) as connection:
            connection.execute("UPDATE transactions SET bill_id = NULL, bill_month = NULL WHERE bill_id = ?", (bill_id,))
            cursor = connection.execute("DELETE FROM bills WHERE id = ?", (bill_id,))
            if cursor.rowcount == 0:
                raise LookupError("Budget bill was not found.")

    def add_goal(self, title: str, target_cents: int, saved_cents: int) -> int:
        values = _goal_values(title, target_cents, saved_cents)
        with self._connection(write=True) as connection:
            cursor = connection.execute("INSERT INTO goals (title, target_cents, saved_cents) VALUES (?, ?, ?)", values)
            return cursor.lastrowid

    def edit_goal(self, goal_id: int, title: str, target_cents: int, saved_cents: int) -> None:
        _validate_id(goal_id, "goal")
        values = _goal_values(title, target_cents, saved_cents)
        with self._connection(write=True) as connection:
            cursor = connection.execute(
                "UPDATE goals SET title = ?, target_cents = ?, saved_cents = ? WHERE id = ?", (*values, goal_id)
            )
            if cursor.rowcount == 0:
                raise LookupError("Savings goal was not found.")

    def delete_goal(self, goal_id: int) -> None:
        _validate_id(goal_id, "goal")
        with self._connection(write=True) as connection:
            cursor = connection.execute("DELETE FROM goals WHERE id = ?", (goal_id,))
            if cursor.rowcount == 0:
                raise LookupError("Savings goal was not found.")


def _payday_revision(today: date, plan: PaydayPlan | None, cash_change: int) -> str:
    # Fingerprint the displayed numbers. Descriptions or unrelated budget edits can change safely.
    amounts = (
        plan.start, plan.payday, plan.balance_cents, plan.reserve_cents,
        plan.future_expenses_cents, plan.bills_cents, plan.bill_count,
    ) if plan else None
    return sha256(repr((today, amounts, cash_change)).encode("ascii")).hexdigest()


def _payday_snapshot(connection: sqlite3.Connection, today: date) -> tuple[PaydayPlan | None, str]:
    row = connection.execute(
        "SELECT start, payday, balance_cents, reserve_cents, start_net_cents FROM payday_plan WHERE id = 1"
    ).fetchone()
    if row is None:
        return None, _payday_revision(today, None, _ledger_net(connection, today, today))
    start, payday = date.fromisoformat(row[0]), date.fromisoformat(row[1])
    balance, reserve, start_net = row[2:]
    if not start <= today < payday:
        plan = PaydayPlan(start, payday, balance, reserve, 0, 0, (), 0, 0)
        return plan, _payday_revision(today, plan, _ledger_net(connection, today, today))

    change = _ledger_net(connection, start, today) - start_net
    future_expenses = connection.execute(
        """
        SELECT COALESCE(SUM(amount_cents), 0) FROM transactions
        WHERE kind = 'expense' AND entry_date > ? AND entry_date < ?
        """,
        (today.isoformat(), payday.isoformat()),
    ).fetchone()[0]
    bills, total, count = _unpaid_bills_before(connection, payday)
    plan = PaydayPlan(start, payday, balance, reserve, change, future_expenses, bills, total, count)
    return plan, _payday_revision(today, plan, change)


def _ledger_net(connection: sqlite3.Connection, start: date, end: date) -> int:
    return connection.execute(
        """
        SELECT COALESCE(SUM(CASE WHEN kind = 'income' THEN amount_cents ELSE -amount_cents END), 0)
        FROM transactions WHERE entry_date BETWEEN ? AND ?
        """,
        (start.isoformat(), end.isoformat()),
    ).fetchone()[0]


def _month_number(day: date) -> int:
    return day.year * 12 + day.month - 1


def _unpaid_occurrences(bill: BudgetBill, months: range, paid: set[int]) -> Iterator[BudgetBill]:
    day = int(bill.due_date[-2:])
    for number in months:
        if number not in paid:
            year, index = divmod(number, 12)
            due = date(year, index + 1, min(day, monthrange(year, index + 1)[1]))
            yield replace(bill, due_date=due.isoformat())


def _unpaid_bills_before(connection: sqlite3.Connection, payday: date) -> tuple[tuple[BudgetBill, ...], int, int]:
    # A payment before payday is already covered by the snapshot, ledger change or future expenses.
    paid_months: dict[int, set[int]] = {}
    later_payments: dict[tuple[int, str], str] = {}
    for bill_id, month, paid_on in connection.execute(
        "SELECT bill_id, bill_month, entry_date FROM transactions WHERE bill_id IS NOT NULL AND bill_month <= ?",
        (payday.isoformat()[:7],),
    ):
        if paid_on < payday.isoformat():
            paid_months.setdefault(bill_id, set()).add(_month_number(date.fromisoformat(f"{month}-01")))
        else:
            later_payments[bill_id, month] = paid_on

    rows = connection.execute(
        """
        SELECT b.id, b.title, b.due_date, b.amount_cents, c.id, c.name, b.recurring
        FROM bills AS b JOIN categories AS c ON c.id = b.category_id WHERE b.due_date < ?
        """,
        (payday.isoformat(),),
    )
    schedules = []
    total = count = 0
    for bill_id, title, due_date, amount, category_id, name, recurring in rows:
        due = date.fromisoformat(due_date)
        first = _month_number(due)
        # Include the payday month only if its due day precedes payday. A clamped
        # month-end bill can never fall strictly before payday in that month.
        stop = _month_number(payday) + int(due.day < payday.day) if recurring else first + 1
        months = range(first, stop)
        paid = paid_months.get(bill_id, set())
        outstanding = len(months) - sum(month in months for month in paid)
        if outstanding:
            count += outstanding
            total += amount * outstanding
            bill = BudgetBill(bill_id, title, due_date, amount, category_id, name, bool(recurring), None)
            schedules.append(_unpaid_occurrences(bill, months, paid))

    # Count even the oldest arrears, but only materialize the first few dates across all schedules.
    ordered = merge(*schedules, key=lambda bill: (bill.due_date, bill.id))
    displayed = tuple(
        replace(bill, paid_on=later_payments.get((bill.id, bill.due_date[:7])))
        for bill in islice(ordered, _PAYDAY_BILL_LIMIT)
    )
    return displayed, total, count


def _bills_for_month(connection: sqlite3.Connection, month: str, last_day: int) -> tuple[BudgetBill, ...]:
    rows = connection.execute(
        """
        SELECT b.id, b.title, b.due_date, b.amount_cents, c.id, c.name, b.recurring, payment.entry_date
        FROM bills AS b JOIN categories AS c ON c.id = b.category_id
        LEFT JOIN transactions AS payment ON payment.bill_id = b.id AND payment.bill_month = ?
        WHERE b.due_date BETWEEN ? AND ? OR (b.recurring = 1 AND b.due_date < ?)
        """,
        (month, f"{month}-01", f"{month}-{last_day:02d}", f"{month}-01"),
    )
    bills = []
    for bill_id, title, due_date, amount, category_id, name, recurring, paid_on in rows:
        day = min(int(due_date[-2:]), last_day)
        bills.append(BudgetBill(bill_id, title, f"{month}-{day:02d}", amount, category_id, name, bool(recurring), paid_on))
    return tuple(sorted(bills, key=lambda bill: (bill.due_date, bill.id)))


def _validate_month(value: str) -> date:
    try:
        selected = date.fromisoformat(f"{value}-01")
    except ValueError:
        raise ValueError("Choose a month using YYYY-MM.") from None
    if selected.isoformat()[:7] != value:
        raise ValueError("Choose a month using YYYY-MM.")
    return selected


def _validate_date(value: str) -> None:
    try:
        if date.fromisoformat(value).isoformat() == value:
            return
    except (ValueError, TypeError):
        pass
    raise ValueError("Choose a date using YYYY-MM-DD.")


def _validate_amount(cents: int, *, minimum: int) -> None:
    if type(cents) is not int or not minimum <= cents <= MAX_AMOUNT_CENTS:
        qualifier = " at least $0.01 and" if minimum else " nonnegative and"
        raise ValueError(f"Enter an amount that is{qualifier} no more than $999,999,999.99.")


def _validate_id(value: int | None, item: str) -> None:
    if type(value) is not int or not 0 < value <= 2**63 - 1:
        raise ValueError(f"Choose a valid budget {item}.")


def _clean_text(value: str, name: str, limit: int) -> str:
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if not text or len(text) > limit:
        raise ValueError(f"Enter a {name} between 1 and {limit} characters.")
    return text


def _category_key(name: str) -> str:
    return normalize("NFC", name.casefold())


def _require_category(connection: sqlite3.Connection, category_id: int) -> None:
    if connection.execute("SELECT id FROM categories WHERE id = ?", (category_id,)).fetchone() is None:
        raise LookupError("Budget category was not found.")


def _require_manual_transaction(connection: sqlite3.Connection, transaction_id: int) -> None:
    row = connection.execute("SELECT bill_id FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
    if row is None:
        raise LookupError("Budget transaction was not found.")
    if row[0] is not None:
        raise ValueError("Update or undo this payment from the bill where it was recorded.")


def _transaction_values(
    kind: str, title: str, amount_cents: int, entry_date: str, category_id: int | None
) -> tuple[str, str, int, str, int | None]:
    if kind not in ("income", "expense"):
        raise ValueError("Choose income or expense.")
    title = _clean_text(title, "transaction name", MAX_TITLE_LENGTH)
    _validate_amount(amount_cents, minimum=1)
    _validate_date(entry_date)
    if kind == "expense":
        _validate_id(category_id, "category")
    else:
        category_id = None
    return kind, title, amount_cents, entry_date, category_id


def _goal_values(title: str, target_cents: int, saved_cents: int) -> tuple[str, int, int]:
    title = _clean_text(title, "goal name", MAX_TITLE_LENGTH)
    _validate_amount(target_cents, minimum=1)
    _validate_amount(saved_cents, minimum=0)
    return title, target_cents, saved_cents
