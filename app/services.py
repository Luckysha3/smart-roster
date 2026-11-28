from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date, datetime, timezone

from app.extensions import db
from app.models import (
    Assignment,
    ChangeLog,
    CompOff,
    Employee,
    RosterEntry,
    RosterVersion,
    load_problem_from_db,
)
from engine.backups import apply_backup_simulation, suggest_backups
from engine.coverage import (
    holiday_date_set,
    month_dates,
    required_coverage,
)
from engine.generator import generate_roster
from engine.types import (
    Issue,
    RosterEntryData,
    RosterProblem,
    RosterStatus,
    Severity,
)
from engine.validator import group_issues, validate


def default_month() -> str:
    latest = RosterVersion.query.order_by(RosterVersion.month.desc()).first()
    if latest:
        return latest.month
    return "2026-12"


def get_or_create_version(month: str) -> RosterVersion:
    version = (
        RosterVersion.query.filter_by(month=month)
        .order_by(RosterVersion.id.desc())
        .first()
    )
    if version is None:
        version = RosterVersion(month=month, status="draft")
        db.session.add(version)
        db.session.commit()
    return version


def load_entries_for_month(month: str) -> list[RosterEntryData]:
    rows = (
        RosterEntry.query.filter_by(month=month)
        .order_by(RosterEntry.employee_id, RosterEntry.date)
        .all()
    )
    return [r.to_engine() for r in rows]


def _issue_key(issue: Issue) -> tuple:
    return (
        issue.severity.value,
        issue.type.value,
        issue.brand,
        issue.process,
        issue.employee,
        issue.date.isoformat() if issue.date else None,
    )


def compute_issue_diff(
    before: list[Issue],
    after: list[Issue],
    before_grouped: list | None = None,
    after_grouped: list | None = None,
) -> dict:
    before_map = {_issue_key(i): i for i in before}
    after_map = {_issue_key(i): i for i in after}

    resolved = [i.to_dict() for k, i in before_map.items() if k not in after_map]
    introduced = [i.to_dict() for k, i in after_map.items() if k not in before_map]

    affected_brands = sorted(
        {
            i["brand"]
            for i in (resolved + introduced)
            if i.get("brand")
        }
    )
    b_groups = before_grouped if before_grouped is not None else group_issues(before)
    a_groups = after_grouped if after_grouped is not None else group_issues(after)
    return {
        "errors_before": sum(1 for g in b_groups if g.severity == Severity.ERROR),
        "errors_after": sum(1 for g in a_groups if g.severity == Severity.ERROR),
        "raw_errors_before": sum(1 for i in before if i.severity == Severity.ERROR),
        "raw_errors_after": sum(1 for i in after if i.severity == Severity.ERROR),
        "warnings_before": sum(1 for i in before if i.severity == Severity.WARNING),
        "warnings_after": sum(1 for i in after if i.severity == Severity.WARNING),
        "resolved": resolved,
        "introduced": introduced,
        "affected_brands": affected_brands,
    }


def log_change(month: str, action: str, details: str) -> None:
    db.session.add(ChangeLog(month=month, action=action, details=details))


def ensure_roster_generated(month: str) -> tuple[RosterProblem, list[RosterEntryData], list[Issue]]:
    problem = load_problem_from_db(month)
    entries = load_entries_for_month(month)
    if not entries and problem.employees:
        res = generate_and_persist_roster(month, preserve_locked=True)
        return res["problem"], res["entries"], res["issues"]
    issues = validate(entries, problem, dates=month_dates(month))
    return problem, entries, issues


def generate_and_persist_roster(month: str, preserve_locked: bool = True) -> dict:
    problem = load_problem_from_db(month)
    existing_entries = load_entries_for_month(month)
    before_issues = validate(existing_entries, problem, dates=month_dates(month)) if existing_entries else []

    result = generate_roster(
        problem,
        existing_entries=existing_entries,
        preserve_locked=preserve_locked,
    )

    # Persist auto-granted comp-offs for ALL_365 holiday work if not already present
    existing_compoff_keys = {
        (co.employee_id, co.date, co.reason) for co in CompOff.query.all()
    }
    for co in result.auto_granted_comp_offs:
        key = (co.employee_id, co.date, co.reason)
        if key not in existing_compoff_keys:
            db.session.add(
                CompOff(
                    employee_id=co.employee_id,
                    date=co.date,
                    status=co.status,
                    reason=co.reason,
                )
            )
            existing_compoff_keys.add(key)

    # Upsert RosterEntry rows for active employees
    existing_rows = {
        (r.employee_id, r.date): r
        for r in RosterEntry.query.filter_by(month=month).all()
    }
    active_keys = {(e.employee_id, e.date) for e in result.entries}
    for key, row in list(existing_rows.items()):
        if key not in active_keys:
            db.session.delete(row)

    for entry in result.entries:
        key = (entry.employee_id, entry.date)
        row = existing_rows.get(key)
        if row is None:
            db.session.add(
                RosterEntry(
                    month=month,
                    employee_id=entry.employee_id,
                    date=entry.date,
                    status=entry.status.value,
                    locked=entry.locked,
                    source=entry.source,
                )
            )
        else:
            row.status = entry.status.value
            row.locked = entry.locked
            row.source = entry.source

    version = get_or_create_version(month)
    version.status = "draft"
    version.created_at = datetime.now(timezone.utc)

    mode_label = "Regenerated unlocked cells" if preserve_locked else "Full roster rebuild"
    log_change(
        month,
        "GENERATE",
        f"{mode_label}: {len(result.entries)} entries, {sum(1 for i in result.issues if i.severity == Severity.ERROR)} errors.",
    )
    db.session.commit()

    refreshed_problem = load_problem_from_db(month)
    refreshed_entries = load_entries_for_month(month)
    after_issues = validate(refreshed_entries, refreshed_problem, dates=month_dates(month))
    before_grouped = group_issues(before_issues, problem, existing_entries) if existing_entries else []
    after_grouped = group_issues(after_issues, refreshed_problem, refreshed_entries)

    return {
        "problem": refreshed_problem,
        "entries": refreshed_entries,
        "issues": after_issues,
        "grouped_issues": after_grouped,
        "feasible": not any(i.severity == Severity.ERROR for i in after_issues),
        "diff": compute_issue_diff(before_issues, after_issues, before_grouped, after_grouped) if existing_entries else None,
    }


def update_roster_cell(
    month: str,
    employee_id: int,
    target_date: date,
    new_status: RosterStatus,
    locked: bool,
) -> dict:
    problem = load_problem_from_db(month)
    before_entries = load_entries_for_month(month)
    before_issues = validate(before_entries, problem, dates=month_dates(month))

    row = RosterEntry.query.filter_by(
        month=month, employee_id=employee_id, date=target_date
    ).first()
    old_status = row.status if row else "NONE"
    if row is None:
        row = RosterEntry(
            month=month,
            employee_id=employee_id,
            date=target_date,
            status=new_status.value,
            locked=locked,
            source="manual",
        )
        db.session.add(row)
    else:
        row.status = new_status.value
        row.locked = locked
        row.source = "manual"

    emp = db.session.get(Employee, employee_id)
    emp_name = emp.name if emp else f"Employee #{employee_id}"
    log_change(
        month,
        "CELL_EDIT",
        f"{emp_name} on {target_date.isoformat()}: {old_status} -> {new_status.value} (locked={locked}).",
    )

    version = get_or_create_version(month)
    version.status = "draft"
    db.session.commit()

    after_entries = load_entries_for_month(month)
    after_issues = validate(after_entries, problem, dates=month_dates(month))
    before_grouped = group_issues(before_issues, problem, before_entries)
    after_grouped = group_issues(after_issues, problem, after_entries)
    diff = compute_issue_diff(before_issues, after_issues, before_grouped, after_grouped)

    return {
        "entry": row.to_engine(),
        "issues": after_issues,
        "grouped_issues": after_grouped,
        "diff": diff,
    }


def get_backup_suggestions_for_gap(
    month: str,
    target_date: date,
    process_id: int,
    limit: int = 8,
) -> list[dict]:
    problem = load_problem_from_db(month)
    entries = load_entries_for_month(month)
    candidates = suggest_backups(entries, problem, target_date, process_id, limit=limit)
    return [c.to_dict() for c in candidates]


def apply_backup_choice(
    month: str,
    employee_id: int,
    process_id: int,
    target_date: date,
) -> dict:
    problem = load_problem_from_db(month)
    before_entries = load_entries_for_month(month)
    before_issues = validate(before_entries, problem, dates=month_dates(month))

    sim_entries, sim_problem = apply_backup_simulation(
        before_entries, problem, employee_id, process_id, target_date
    )

    # Persist Assignment if needed
    existing_assign = Assignment.query.filter_by(
        employee_id=employee_id, process_id=process_id
    ).first()
    if existing_assign is None:
        db.session.add(Assignment(employee_id=employee_id, process_id=process_id))

    # Persist changed RosterEntry rows (including any moved replacement WEEKLY_OFF)
    before_map = {(e.employee_id, e.date): e for e in before_entries}
    for entry in sim_entries:
        prev = before_map.get((entry.employee_id, entry.date))
        if prev is None or prev.status != entry.status or prev.locked != entry.locked:
            row = RosterEntry.query.filter_by(
                month=month, employee_id=entry.employee_id, date=entry.date
            ).first()
            if row is None:
                db.session.add(
                    RosterEntry(
                        month=month,
                        employee_id=entry.employee_id,
                        date=entry.date,
                        status=entry.status.value,
                        locked=entry.locked,
                        source="manual",
                    )
                )
            else:
                row.status = entry.status.value
                row.locked = entry.locked
                row.source = "manual"

    emp = db.session.get(Employee, employee_id)
    log_change(
        month,
        "APPLY_BACKUP",
        f"Assigned backup {emp.name if emp else employee_id} to process #{process_id} on {target_date.isoformat()}.",
    )
    version = get_or_create_version(month)
    version.status = "draft"
    db.session.commit()

    after_problem = load_problem_from_db(month)
    after_entries = load_entries_for_month(month)
    after_issues = validate(after_entries, after_problem, dates=month_dates(month))
    before_grouped = group_issues(before_issues, problem, before_entries)
    after_grouped = group_issues(after_issues, after_problem, after_entries)
    diff = compute_issue_diff(before_issues, after_issues, before_grouped, after_grouped)

    return {
        "issues": after_issues,
        "grouped_issues": after_grouped,
        "diff": diff,
    }


def build_view_context(
    month: str,
    problem: RosterProblem,
    entries: list[RosterEntryData],
    issues: list[Issue],
) -> dict:
    dates = month_dates(month)
    holiday_map = {h.date: h for h in problem.holidays if h.scope == "company-wide"}
    holiday_dates = holiday_date_set(problem.holidays)
    entry_map = {(e.employee_id, e.date): e for e in entries}

    brands_by_id = {b.id: b for b in problem.brands}
    pods_by_id = {p.id: p for p in problem.pods}
    procs_by_id = {p.id: p for p in problem.processes}

    proc_assignees: dict[int, list[int]] = defaultdict(list)
    emp_procs: dict[int, list] = defaultdict(list)
    emp_brands: dict[int, list[str]] = defaultdict(list)
    brand_employees: dict[int, set[int]] = defaultdict(set)

    for assign in problem.assignments:
        proc = procs_by_id.get(assign.process_id)
        if proc is None:
            continue
        if assign.employee_id not in proc_assignees[proc.id]:
            proc_assignees[proc.id].append(assign.employee_id)
        if proc not in emp_procs[assign.employee_id]:
            emp_procs[assign.employee_id].append(proc)
        brand = brands_by_id.get(proc.brand_id)
        if brand and brand.name not in emp_brands[assign.employee_id]:
            emp_brands[assign.employee_id].append(brand.name)
        brand_employees[proc.brand_id].add(assign.employee_id)

    # Process x Date coverage matrix
    process_daily: dict[tuple[int, date], dict] = {}
    day_health: dict[date, dict] = {}
    brand_daily: dict[tuple[int, date], dict] = {}

    for d in dates:
        day_gaps = 0
        day_req_total = 0
        day_act_total = 0
        for proc in problem.processes:
            req = required_coverage(proc, d, holiday_dates)
            act = sum(
                1
                for eid in proc_assignees.get(proc.id, [])
                if (ent := entry_map.get((eid, d))) is not None
                and ent.status == RosterStatus.WORKING
            )
            if req == 0:
                state = "closed"
            elif act < req:
                state = "red"
                day_gaps += 1
            elif act == req:
                state = "green"
            else:
                state = "amber"  # over-covered / buffer > min_staff

            process_daily[(proc.id, d)] = {
                "req": req,
                "act": act,
                "state": state,
            }
            day_req_total += req
            day_act_total += min(act, req) if req > 0 else 0

        day_health[d] = {
            "gaps": day_gaps,
            "req_total": day_req_total,
            "act_total": day_act_total,
            "state": "red" if day_gaps > 0 else "green",
        }

        for brand in problem.brands:
            b_procs = [p for p in problem.processes if p.brand_id == brand.id]
            b_req = sum(process_daily[(p.id, d)]["req"] for p in b_procs)
            b_act = sum(process_daily[(p.id, d)]["act"] for p in b_procs)
            has_red = any(process_daily[(p.id, d)]["state"] == "red" for p in b_procs)
            if b_req == 0:
                b_state = "closed"
            elif has_red:
                b_state = "red"
            elif any(process_daily[(p.id, d)]["act"] > process_daily[(p.id, d)]["req"] for p in b_procs):
                b_state = "amber"
            else:
                b_state = "green"
            brand_daily[(brand.id, d)] = {"req": b_req, "act": b_act, "state": b_state}

    # Employee summaries
    emp_stats: dict[int, dict] = {}
    for emp in problem.employees:
        counts = {s.value: 0 for s in RosterStatus}
        for d in dates:
            ent = entry_map.get((emp.id, d))
            if ent:
                counts[ent.status.value] += 1
        emp_stats[emp.id] = {
            "counts": counts,
            "brands": emp_brands.get(emp.id, []),
            "processes": [
                f"{brands_by_id[p.brand_id].name} · {p.name}"
                for p in emp_procs.get(emp.id, [])
                if p.brand_id in brands_by_id
            ],
        }

    # Cell issue lookup for visual highlight badges
    cell_error_dates: set[tuple[int, date]] = set()
    date_error_cols: set[date] = set()
    for issue in issues:
        if issue.severity == Severity.ERROR:
            if issue.date:
                date_error_cols.add(issue.date)
            if issue.employee_id and issue.date:
                cell_error_dates.add((issue.employee_id, issue.date))

    grouped_issues = group_issues(issues, problem=problem, entries=entries)
    error_count = sum(1 for g in grouped_issues if g.severity == Severity.ERROR)
    raw_error_count = sum(1 for i in issues if i.severity == Severity.ERROR)
    warning_count = sum(1 for i in issues if i.severity == Severity.WARNING)
    pref_warnings = sum(1 for i in issues if i.type.value == "PREFERENCE_VIOLATED")

    return {
        "month": month,
        "dates": dates,
        "holiday_map": holiday_map,
        "entry_map": entry_map,
        "brands_by_id": brands_by_id,
        "pods_by_id": pods_by_id,
        "procs_by_id": procs_by_id,
        "proc_assignees": proc_assignees,
        "brand_employees": brand_employees,
        "process_daily": process_daily,
        "brand_daily": brand_daily,
        "day_health": day_health,
        "emp_stats": emp_stats,
        "cell_error_dates": cell_error_dates,
        "date_error_cols": date_error_cols,
        "grouped_issues": grouped_issues,
        "grouped_issues_json": [g.to_dict() for g in grouped_issues],
        "error_count": error_count,
        "raw_error_count": raw_error_count,
        "warning_count": warning_count,
        "pref_warnings": pref_warnings,
    }


def export_roster_csv(month: str) -> str:
    problem = load_problem_from_db(month)
    entries = load_entries_for_month(month)
    dates = month_dates(month)
    entry_map = {(e.employee_id, e.date): e for e in entries}
    pods_by_id = {p.id: p.name for p in problem.pods}

    buf = io.StringIO()
    writer = csv.writer(buf)
    header = ["Employee", "Pod", "Role"] + [d.isoformat() for d in dates]
    writer.writerow(header)

    for emp in sorted(problem.employees, key=lambda e: (e.pod_id or 0, e.name)):
        if not emp.active:
            continue
        row = [
            emp.name,
            pods_by_id.get(emp.pod_id, "Unassigned"),
            "Pod Lead" if emp.is_pod_lead else "Associate",
        ]
        for d in dates:
            ent = entry_map.get((emp.id, d))
            if ent is None:
                row.append("")
            else:
                suffix = " [LOCKED]" if ent.locked else ""
                row.append(f"{ent.status.value}{suffix}")
        writer.writerow(row)
    return buf.getvalue()
