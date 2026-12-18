from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal
import re
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Path, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.application.budget import BudgetStore, PaydayConflict
from app.web.dependencies import dashboard_now, page_context, templates, todo_link_context
from app.web.payday import PaydayEstimate
from app.web.security import require_csrf


router = APIRouter()
BudgetID = Annotated[int, Path(gt=0, le=2**63 - 1)]
BudgetChange = Callable[[BudgetStore, dict[str, str], str], object]


def _today(request: Request) -> str:
    return dashboard_now(request).date().isoformat()


def _month(value: str) -> str:
    if re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", value) and value[:4] != "0000":
        return value
    raise ValueError("Choose a month using YYYY-MM.")


def _shift_month(month: str, offset: int) -> str | None:
    index = (int(month[:4]) - 1) * 12 + int(month[-2:]) - 1 + offset
    year, month_index = divmod(index, 12)
    return f"{year + 1:04d}-{month_index + 1:02d}" if 0 <= year < 9999 else None


def _amount(value: str, *, signed: bool = False) -> int:
    value = value.strip()
    sign = "-?" if signed else ""
    if not re.fullmatch(sign + r"(?:[0-9]{1,9}(?:\.[0-9]{1,2})?|\.[0-9]{1,2})", value):
        raise ValueError("Enter a dollar amount with up to two decimal places.")
    return int(Decimal(value) * 100)


def _identifier(value: str) -> int:
    if re.fullmatch(r"[0-9]{1,19}", value) and 0 < int(value) <= 2**63 - 1:
        return int(value)
    raise ValueError("Choose a budget category.")


def _money(cents: int) -> str:
    return f"{'−' if cents < 0 else ''}${Decimal(abs(cents)) / 100:,.2f}"


def _money_input(cents: int | None) -> str:
    return "" if cents is None else f"{Decimal(cents) / 100:.2f}"


def _render_budget(
    request: Request, month: str, *, error: str | None = None, status_code: int = 200,
    payday_draft: dict[str, str] | None = None,
):
    current = dashboard_now(request).date()
    today = current.isoformat()
    store = request.app.state.budget_store
    budget = store.month_view(month)
    plan, revision = store.payday_snapshot(current) if month == today[:7] else (None, "")
    # A validation error must not pair a stale balance with a fresh revision on retry.
    if payday_draft and payday_draft.get("revision") != revision:
        payday_draft = {}
        error = "Review the current balance and payday before saving again."
    context = page_context(
        request,
        page_title="Budget",
        budget=budget,
        month=month,
        month_label=datetime.fromisoformat(f"{month}-01").strftime("%B %Y"),
        previous_month=_shift_month(month, -1),
        next_month=_shift_month(month, 1),
        entry_date=today if month == today[:7] else f"{month}-01",
        today=today,
        payday=PaydayEstimate(plan, current) if plan else None,
        payday_revision=revision,
        payday_min=current + timedelta(days=1),
        payday_max=current + timedelta(days=366),
        payday_draft=payday_draft,
        money=_money,
        money_input=_money_input,
        **todo_link_context(request, "bill"),
        **({"error": error} if error else {}),
    )
    return templates(request).TemplateResponse(
        request=request, name="budget.html", context=context, status_code=status_code,
    )


async def _save(request: Request, change: BudgetChange, message: str):
    async with request.form(max_files=0, max_fields=10) as form:
        require_csrf(request, form.get("csrf_token"))
        fields = {key: str(value) for key, value in form.items()}
        repeated = len(form.multi_items()) != len(fields)
    try:
        month = _month(fields.get("month", ""))
    except ValueError as exc:
        return await run_in_threadpool(_render_budget, request, _today(request)[:7], error=str(exc), status_code=400)
    try:
        if repeated:
            raise ValueError("Enter only one value per budget field.")
        destination = await run_in_threadpool(change, request.app.state.budget_store, fields, month)
    except ValueError as exc:
        return await run_in_threadpool(_render_budget, request, month, error=str(exc), status_code=400)
    except LookupError as exc:
        return await run_in_threadpool(_render_budget, request, month, error=str(exc), status_code=404)
    query = urlencode({"month": destination if isinstance(destination, str) else month, "message": message})
    return RedirectResponse(f"/budget?{query}", status_code=303)


def _transaction(fields: dict[str, str]) -> tuple[str, str, int, str, int | None]:
    kind = fields.get("kind", "")
    category = _identifier(fields.get("category_id", "")) if kind == "expense" else None
    return kind, fields.get("title", ""), _amount(fields.get("amount", "")), fields.get("date", "").strip(), category


def _goal(fields: dict[str, str]) -> tuple[str, int, int]:
    return fields.get("title", ""), _amount(fields.get("target", "")), _amount(fields.get("saved", ""))


@router.get("/budget")
def budget_page(request: Request, month: str | None = None):
    current_month = _today(request)[:7]
    try:
        selected = _month(month) if month is not None else current_month
    except ValueError as exc:
        return _render_budget(request, current_month, error=str(exc), status_code=400)
    return _render_budget(request, selected)


def _save_payday(store: BudgetStore, today: date, fields: dict[str, str], revision: str) -> None:
    if fields.get("as_of") != today.isoformat():
        raise ValueError("The day has changed. Check your current balance and save again.")
    day = fields.get("payday", "")
    try:
        payday = date.fromisoformat(day)
    except ValueError:
        raise ValueError("Choose your next payday.") from None
    if day != payday.isoformat():
        raise ValueError("Choose your next payday using YYYY-MM-DD.")
    balance = _amount(fields.get("balance", ""), signed=True)
    reserve = _amount(fields.get("reserve", "").strip() or "0")
    store.save_payday_plan(today, payday, balance, reserve, revision=revision)


@router.post("/budget/payday")
async def save_payday(request: Request):
    async with request.form(max_files=0, max_fields=7) as form:
        require_csrf(request, form.get("csrf_token"))
        fields = {key: str(value) for key, value in form.items()}
        repeated = len(form.multi_items()) != len(fields)
    store = request.app.state.budget_store
    today = dashboard_now(request).date()
    action = fields.pop("action", "")
    revision = fields.pop("revision", "")
    fields.pop("csrf_token", None)
    try:
        unexpected = fields.keys() - {"as_of", "balance", "payday", "reserve"}
        if repeated or unexpected or not re.fullmatch("[0-9a-f]{64}", revision):
            raise ValueError("Check the payday form and try again.")
        if action == "save":
            await run_in_threadpool(_save_payday, store, today, fields, revision)
            message = "Payday plan saved"
        elif action == "clear" and not fields:
            await run_in_threadpool(store.clear_payday_plan, today=today, revision=revision)
            message = "Payday plan cleared"
        else:
            raise ValueError("Choose a valid payday action.")
    except PaydayConflict:
        return await run_in_threadpool(
            _render_budget, request, today.isoformat()[:7], status_code=409, payday_draft={},
            error="Your budget changed while this form was open. Review the latest numbers and try again.",
        )
    except ValueError as exc:
        draft = {key: fields[key][:13] for key in ("balance", "reserve", "payday") if key in fields}
        return await run_in_threadpool(
            _render_budget, request, today.isoformat()[:7], error=str(exc), status_code=400,
            payday_draft={**draft, "revision": revision},
        )
    return RedirectResponse(f"/budget?{urlencode({'message': message})}#payday", status_code=303)


@router.post("/budget/plan")
async def save_income_plan(request: Request):
    return await _save(
        request, lambda store, fields, month: store.set_income_plan(month, _amount(fields.get("planned_income", ""))),
        "Income plan saved",
    )


@router.post("/budget/categories")
async def create_category(request: Request):
    return await _save(request, lambda store, fields, _: store.add_category(fields.get("name", "")), "Category added")


@router.post("/budget/categories/{category_id}")
async def rename_category(category_id: BudgetID, request: Request):
    return await _save(
        request, lambda store, fields, _: store.rename_category(category_id, fields.get("name", "")), "Category updated",
    )


@router.post("/budget/limits")
async def save_limit(request: Request):
    def change(store, fields, month):
        if "limit" not in fields:
            raise ValueError("Enter a limit or leave the field blank to clear it.")
        limit = fields["limit"].strip()
        store.set_limit(month, _identifier(fields.get("category_id", "")), _amount(limit) if limit else None)

    return await _save(request, change, "Limit saved")


@router.post("/budget/copy-limits")
async def copy_limits(request: Request):
    def change(store, fields, month):
        destination = _shift_month(month, 1)
        if destination is None:
            raise ValueError("Choose an earlier month to copy its limits forward.")
        store.copy_limits(month, destination)
        return destination

    return await _save(request, change, "Limits copied into empty categories")


@router.post("/budget/transactions")
async def create_transaction(request: Request):
    def change(store, fields, _month):
        transaction = _transaction(fields)
        store.record_transaction(*transaction)
        return transaction[3][:7]

    return await _save(request, change, "Transaction added")


@router.post("/budget/transactions/{transaction_id}/edit")
async def edit_transaction(transaction_id: BudgetID, request: Request):
    def change(store, fields, _month):
        transaction = _transaction(fields)
        store.edit_transaction(transaction_id, *transaction)
        return transaction[3][:7]

    return await _save(request, change, "Transaction updated")


@router.post("/budget/transactions/{transaction_id}/delete")
async def delete_transaction(transaction_id: BudgetID, request: Request):
    return await _save(request, lambda store, _fields, _month: store.delete_transaction(transaction_id), "Transaction deleted")


@router.post("/budget/bills")
async def create_bill(request: Request):
    def change(store, fields, _month):
        due_date = fields.get("date", "").strip()
        store.add_bill(
            fields.get("title", ""), _identifier(fields.get("category_id", "")), _amount(fields.get("amount", "")),
            due_date, fields.get("recurring") == "on",
        )
        return due_date[:7]

    return await _save(request, change, "Bill added")


@router.post("/budget/bills/{bill_id}/payment")
async def update_bill_payment(bill_id: BudgetID, request: Request):
    def change(store, fields, month):
        # Only Undo payment submits an explicitly empty date.
        if "paid_on" not in fields:
            raise ValueError("Choose a payment date or use Undo payment.")
        store.set_bill_paid(bill_id, month, fields["paid_on"] or None)

    return await _save(request, change, "Bill payment updated")


@router.post("/budget/bills/{bill_id}/delete")
async def delete_bill(bill_id: BudgetID, request: Request):
    def change(store, _fields, _month):
        store.delete_bill(bill_id)
        request.app.state.todo_connections.remove_for_bill(bill_id)

    return await _save(request, change, "Bill removed")


@router.post("/budget/goals")
async def create_goal(request: Request):
    return await _save(request, lambda store, fields, _: store.add_goal(*_goal(fields)), "Savings goal added")


@router.post("/budget/goals/{goal_id}/edit")
async def edit_goal(goal_id: BudgetID, request: Request):
    return await _save(request, lambda store, fields, _: store.edit_goal(goal_id, *_goal(fields)), "Savings goal updated")


@router.post("/budget/goals/{goal_id}/delete")
async def delete_goal(goal_id: BudgetID, request: Request):
    return await _save(request, lambda store, _fields, _month: store.delete_goal(goal_id), "Savings goal removed")
