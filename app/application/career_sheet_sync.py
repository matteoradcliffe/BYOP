"""Conservative three-way synchronization of application fields, never deletions."""
from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, time
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from app.core.actors import ActorContext
from app.modules.career.models import CareerApplication, ApplicationStatus
from app.integrations.career_sheets import save_json

FIELDS = ("company", "position", "date applied", "application status", "details",
          "applicant portal", "next action", "follow-up date")
ID_HEADER = "personal ops id"
ACTOR = ActorContext.local_cli()


def date_value(text: str, fallback: str = "") -> str:
    if not text:
        return ""
    for pattern in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            pass
    # Existing yearless dates can inherit their already imported year, never today.
    if fallback and text.count("/") == 1:
        return date_value(text + "/" + fallback[:4])
    raise ValueError("Application dates must include a year (YYYY-MM-DD or MM/DD/YYYY)")


def status_value(text: str) -> str:
    text = text.strip().casefold().replace(" ", "_").replace("-", "_")
    if text in {"", "in_progress"}:
        text = "preparing"
    return ApplicationStatus(text).value


def merge_fields(local: dict, remote: dict, baseline: dict | None) -> tuple[dict, list[str]]:
    result, conflicts = {}, []
    for field in FIELDS:
        left, right = local[field], remote[field]
        if left == right:
            result[field] = left
        elif baseline is None:
            if left and right:
                conflicts.append(field)
            else:
                result[field] = left or right
        elif left == baseline[field]:
            result[field] = right
        elif right == baseline[field]:
            result[field] = left
        else:
            conflicts.append(field)
    return result, conflicts


def local_fields(application, opportunity, timezone: ZoneInfo) -> dict:
    return {
        "company": opportunity.company.strip(), "position": opportunity.role_title.strip(),
        "date applied": application.applied_at.astimezone(timezone).date().isoformat() if application.applied_at else "",
        "application status": application.status.value,
        "details": opportunity.description_notes or "", "applicant portal": opportunity.source_url or "",
        "next action": application.next_action or "",
        "follow-up date": application.next_action_due_at.astimezone(timezone).date().isoformat() if application.next_action_due_at else "",
    }


def parse_rows(rows: list, existing: dict) -> tuple[int, dict, list]:
    headers = []
    for index, row in enumerate(rows):
        columns = {str(value).strip().casefold(): col for col, value in enumerate(row) if str(value).strip()}
        if set(FIELDS).issubset(columns):
            headers.append((index, columns))
    if len(headers) != 1:
        raise ValueError("Expected exactly one application table with all eight tracker columns")
    header, columns = headers[0]
    if ID_HEADER not in columns:
        new_column = max(columns.values()) + 1
        if any(len(row) > new_column and str(row[new_column]).strip() for row in rows):
            raise ValueError("The proposed Personal Ops ID column is occupied")
        columns[ID_HEADER] = new_column
    parsed, seen_ids, seen_keys = [], set(), set()
    for index, row in enumerate(rows[header + 1:], start=header + 2):
        def cell(name):
            col = columns[name]
            return str(row[col]).strip() if col < len(row) else ""
        values = {field: cell(field) for field in FIELDS}
        reference = cell(ID_HEADER)
        if reference and reference not in existing:
            raise ValueError(f"Sheet row {index} has an unknown Personal Ops ID; sync paused")
        if not any(values.values()) and not reference:
            continue
        if not values["company"] or not values["position"]:
            raise ValueError(f"Sheet row {index} needs both Company and Position")
        key = (values["company"].casefold(), values["position"].casefold())
        if key in seen_keys or (reference and reference in seen_ids):
            raise ValueError(f"Duplicate application identity in sheet row {index}; sync paused")
        seen_keys.add(key)
        if reference:
            seen_ids.add(reference)
        candidate = existing.get(reference) if reference else next(
            (value for value in existing.values() if
             (value["company"].casefold(), value["position"].casefold()) == key), None)
        values["date applied"] = date_value(values["date applied"], (candidate or {}).get("date applied", ""))
        values["follow-up date"] = date_value(values["follow-up date"])
        values["application status"] = status_value(values["application status"])
        if values["follow-up date"] and not values["next action"]:
            raise ValueError(f"Sheet row {index} has a follow-up date but no Next Action")
        parsed.append((index, reference, values))
    return header + 1, columns, parsed


def _timestamp(value: str, timezone: ZoneInfo):
    return datetime.combine(datetime.fromisoformat(value).date(), time(12), tzinfo=timezone) if value else None


def apply_local(service, app_id, fields, timezone, spreadsheet_id):
    now = datetime.now(UTC)
    if app_id is None:
        opportunity = service.create_opportunity(
            ACTOR, company=fields["company"], role_title=fields["position"],
            source="Google Sheets", opportunity_type="other", external_reference=spreadsheet_id + ":synced",
            source_url=fields["applicant portal"] or None, description_notes=fields["details"],
        )
        application, _ = service.repository.create_application_with_event(CareerApplication(
            opportunity_id=opportunity.id, status=fields["application status"],
            applied_at=_timestamp(fields["date applied"], timezone),
            next_action=fields["next action"] or None,
            next_action_due_at=_timestamp(fields["follow-up date"], timezone),
            created_at=now, updated_at=now,
        ), note="Imported through two-way Google Sheets sync")
        return application.id
    application = service.get_application(ACTOR, app_id)
    opportunity = service.get_opportunity(ACTOR, application.opportunity_id)
    changes = dict(company=fields["company"], role_title=fields["position"],
                   source_url=fields["applicant portal"] or None, description_notes=fields["details"])
    if any(getattr(opportunity, key) != value for key, value in changes.items()):
        service.update_opportunity(ACTOR, opportunity.id, **changes)
    updated = replace(application, status=ApplicationStatus(fields["application status"]),
                      applied_at=application.applied_at if local_fields(application, opportunity, timezone)["date applied"] == fields["date applied"] else _timestamp(fields["date applied"], timezone),
                      next_action=fields["next action"] or None,
                      next_action_due_at=application.next_action_due_at if local_fields(application, opportunity, timezone)["follow-up date"] == fields["follow-up date"] else _timestamp(fields["follow-up date"], timezone), updated_at=now)
    if application.status != updated.status:
        # Sheet corrections are allowed; every status correction retains an audit event.
        service.repository.transition_application(updated, note="Status edited in Google Sheets")
    else:
        service.repository.update_application(updated)
    return app_id


class CareerSheetSync:
    def __init__(self, service, transport, config: dict, settings):
        self.service, self.transport, self.config, self.settings = service, transport, config, settings
        self.timezone = ZoneInfo(settings.timezone)

    def snapshot(self):
        applications = self.service.repository.list_applications(limit=500)
        if len(applications) >= 500:
            raise ValueError("Application sync limit reached; sync paused to avoid partial data")
        values = {}
        identities = set()
        for application in applications:
            opportunity = self.service.get_opportunity(ACTOR, application.opportunity_id)
            fields = local_fields(application, opportunity, self.timezone)
            key = (fields["company"].casefold(), fields["position"].casefold())
            if key in identities:
                raise ValueError("Duplicate local company/position; sync needs distinct identities")
            identities.add(key)
            values[f"ops-{application.id}"] = fields
        return values

    def run(self, *, preview: bool = False) -> dict:
        self.service.authorization.require_mutation(ACTOR)
        if self.settings.offline:
            raise ValueError("Sheets sync is disabled in offline mode")
        state_path = Path(self.config["state_path"])
        state_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(state_path, timeout=1) as state:
            state.execute("CREATE TABLE IF NOT EXISTS sync_state (id TEXT PRIMARY KEY, fields TEXT NOT NULL)")
            state.execute("BEGIN IMMEDIATE")  # Only one sync worker may run at a time.
            baseline = {key: json.loads(value) for key, value in state.execute("SELECT id,fields FROM sync_state")}
            local = self.snapshot()
            rows = self.transport.read()
            if len(rows) >= 2000:
                raise ValueError("Sheet read limit reached; sync paused")
            header, columns, records = parse_rows(rows, local)
            work, conflicts, matched = [], [], set()
            for row, reference, remote in records:
                if reference and reference not in local:
                    conflicts.append({"row": row, "reason": "ID has no local application"})
                    continue
                if not reference:
                    reference = next((key for key, value in local.items() if
                        (value["company"].casefold(), value["position"].casefold()) ==
                        (remote["company"].casefold(), remote["position"].casefold())), "")
                if reference in matched:
                    raise ValueError("Multiple sheet rows match one application")
                if reference:
                    matched.add(reference)
                    merged, fields = merge_fields(local[reference], remote, baseline.get(reference))
                    if fields:
                        conflicts.append({"row": row, "id": reference, "fields": fields})
                        continue
                else:
                    merged = remote
                work.append((row, reference, remote, merged))
            next_row = max([header, *(row for row, _, _ in records)]) + 1
            for reference in local.keys() - matched:
                if reference in baseline:
                    conflicts.append({"id": reference, "reason": "Sheet row removed; no deletion propagated"})
                    continue
                work.append((next_row, reference, None, local[reference]))
                next_row += 1
            result = {"checked": len(work), "updated": 0, "conflicts": conflicts, "preview": preview}
            if preview:
                result["changes"] = sum(1 for _, key, remote, merged in work if
                    not key or remote != merged or local.get(key) != merged or key not in baseline)
                return result
            if work:
                backup_dir = self.settings.backup_directory
                backup_dir.mkdir(parents=True, exist_ok=True)
                # Keep the initial complete table snapshot for recovery, including unknown columns.
                backup = backup_dir / "career-sheet-before-first-sync.json"
                if not backup.exists():
                    save_json(backup, {"rows": rows, "spreadsheet_id": self.config["spreadsheet_id"]})
                    with sqlite3.connect(self.settings.database_path) as source, sqlite3.connect(
                        backup_dir / "career-before-first-sheet-sync.db"
                    ) as target:
                        source.backup(target)
                        if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                            raise RuntimeError("Career backup verification failed")
            expected = rows
            for row, reference, remote, merged in work:
                stored_id = str(expected[row - 1][columns[ID_HEADER]]) if row <= len(expected) and columns[ID_HEADER] < len(expected[row - 1]) else ""
                changed = not reference or remote != merged or local.get(reference) != merged or reference not in baseline or stored_id != reference
                if not changed:
                    continue
                if self.snapshot() != local:
                    raise RuntimeError("Applications changed during sync; retry on the next cycle")
                if self.transport.read() != expected:
                    raise RuntimeError("Sheet changed during sync; retry on the next cycle")
                app_id = int(reference.removeprefix("ops-")) if reference else None
                if app_id is None or local[reference] != merged:
                    app_id = apply_local(self.service, app_id, merged, self.timezone, self.config["spreadsheet_id"])
                    reference = f"ops-{app_id}"
                    local = self.snapshot()
                cells = [(header, columns[ID_HEADER], "Personal Ops ID"), (row, columns[ID_HEADER], reference)]
                for field in FIELDS:
                    if remote is None or remote[field] != merged[field]:
                        value = merged[field]
                        if field == "application status":
                            value = "In Progress" if value == "preparing" else value.replace("_", " ").title()
                        cells.append((row, columns[field], value))
                if "last updated" in columns:
                    cells.append((row, columns["last updated"], datetime.now(UTC).isoformat(timespec="seconds")))
                self.transport.write(cells)
                expected = self.transport.read()
                # Verify exact values written before advancing the merge baseline.
                for cell_row, col, value in cells:
                    actual = str(expected[cell_row - 1][col]) if cell_row <= len(expected) and col < len(expected[cell_row - 1]) else ""
                    if actual != value:
                        raise RuntimeError("Sheet write verification failed; sync baseline was not advanced")
                state.execute("INSERT OR REPLACE INTO sync_state VALUES (?,?)", (reference, json.dumps(merged)))
                result["updated"] += 1
            result["last_sync"] = datetime.now(UTC).isoformat()
            save_json(Path(self.config["status_path"]), result)
            return result
