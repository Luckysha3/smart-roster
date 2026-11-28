from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date

from engine.coverage import (
    employee_operating_processes,
    holiday_date_set,
    month_dates,
)
from engine.types import (
    AssignmentData,
    Issue,
    RosterEntryData,
    RosterProblem,
    RosterStatus,
    Severity,
)
from engine.validator import validate


@dataclass(frozen=True)
class BackupCandidate:
    employee_id: int
    employee_name: str
    pod_id: int | None
    pod_name: str
    same_pod: bool
    same_brand: bool
    same_skill: bool
    current_status: str
    current_brands_count: int
    current_processes_count: int
    needs_assignment: bool
    needs_status_change: bool
    errors_before: int
    errors_after: int
    resolved_issues: int
    new_issues: list[Issue]
    creates_new_gap: bool
    impact_summary: str

    def to_dict(self) -> dict:
        return {
            "employee_id": self.employee_id,
            "employee_name": self.employee_name,
            "pod_id": self.pod_id,
            "pod_name": self.pod_name,
            "same_pod": self.same_pod,
            "same_brand": self.same_brand,
            "same_skill": self.same_skill,
            "current_status": self.current_status,
            "current_brands_count": self.current_brands_count,
            "current_processes_count": self.current_processes_count,
            "needs_assignment": self.needs_assignment,
            "needs_status_change": self.needs_status_change,
            "errors_before": self.errors_before,
            "errors_after": self.errors_after,
            "resolved_issues": self.resolved_issues,
            "new_issues": [i.to_dict() for i in self.new_issues],
            "creates_new_gap": self.creates_new_gap,
            "impact_summary": self.impact_summary,
        }


def _issue_signature(issue: Issue) -> tuple:
    return (
        issue.severity.value,
        issue.type.value,
        issue.brand,
        issue.process,
        issue.employee,
        issue.date,
    )


def _best_replacement_off_day(
    entries: list[RosterEntryData],
    problem: RosterProblem,
    employee_id: int,
    displaced_date: date,
    dates: Sequence[date],
) -> date | None:
    """Find the best unlocked WORKING day in the same ISO week to absorb a displaced WEEKLY_OFF."""
    iso_year, iso_week, _ = displaced_date.isocalendar()
    week_days = [
        d for d in dates if d.isocalendar()[:2] == (iso_year, iso_week) and d != displaced_date
    ]
    entry_map = {(e.employee_id, e.date): e for e in entries}
    candidates = [
        d
        for d in week_days
        if (ent := entry_map.get((employee_id, d))) is not None
        and ent.status == RosterStatus.WORKING
        and not ent.locked
    ]
    if not candidates:
        return None

    emp = next((e for e in problem.employees if e.id == employee_id), None)
    prefs = set(emp.preferred_off_days) if emp and emp.preferred_off_days else set()

    best_day = None
    best_score: tuple | None = None
    for cand in candidates:
        trial_entries = [
            replace(e, status=RosterStatus.WEEKLY_OFF, locked=True, source="manual")
            if e.employee_id == employee_id and e.date == cand
            else e
            for e in entries
        ]
        issues = validate(trial_entries, problem, dates=dates)
        err_count = sum(1 for i in issues if i.severity == Severity.ERROR)
        warn_count = sum(1 for i in issues if i.severity == Severity.WARNING)
        score = (
            err_count,
            warn_count,
            0 if cand.weekday() in prefs else 1,
            0 if cand.weekday() == 6 else 1,
            cand,
        )
        if best_score is None or score < best_score:
            best_score = score
            best_day = cand
    return best_day


def apply_backup_simulation(
    entries: Sequence[RosterEntryData],
    problem: RosterProblem,
    employee_id: int,
    process_id: int,
    target_date: date,
) -> tuple[list[RosterEntryData], RosterProblem]:
    """Simulate assigning/activating employee_id on process_id for target_date.

    If the candidate was on WEEKLY_OFF on target_date, moves their weekly off to
    the best non-conflicting WORKING day in the same week so rest constraints hold.
    """
    has_assignment = any(
        a.employee_id == employee_id and a.process_id == process_id
        for a in problem.assignments
    )
    new_assignments = list(problem.assignments)
    if not has_assignment:
        new_assignments.append(
            AssignmentData(employee_id=employee_id, process_id=process_id, allocation_pct=None)
        )
    new_problem = replace(problem, assignments=new_assignments)

    was_weekly_off = False
    new_entries: list[RosterEntryData] = []
    found = False
    for entry in entries:
        if entry.employee_id == employee_id and entry.date == target_date:
            was_weekly_off = entry.status == RosterStatus.WEEKLY_OFF
            new_entries.append(
                replace(entry, status=RosterStatus.WORKING, locked=True, source="manual")
            )
            found = True
        else:
            new_entries.append(entry)

    if not found:
        new_entries.append(
            RosterEntryData(
                month=problem.month,
                employee_id=employee_id,
                date=target_date,
                status=RosterStatus.WORKING,
                locked=True,
                source="manual",
            )
        )

    if was_weekly_off:
        dates = month_dates(problem.month)
        replacement_day = _best_replacement_off_day(
            new_entries, new_problem, employee_id, target_date, dates
        )
        if replacement_day is not None:
            new_entries = [
                replace(e, status=RosterStatus.WEEKLY_OFF, locked=True, source="manual")
                if e.employee_id == employee_id and e.date == replacement_day
                else e
                for e in new_entries
            ]

    return new_entries, new_problem


def suggest_backups(
    entries: Sequence[RosterEntryData],
    problem: RosterProblem,
    target_date: date,
    process_id: int,
    limit: int = 8,
) -> list[BackupCandidate]:
    """Rank candidate backup employees for a process coverage gap on target_date."""
    proc_by_id = {p.id: p for p in problem.processes}
    target_proc = proc_by_id.get(process_id)
    if target_proc is None:
        return []

    dates = month_dates(problem.month)
    holiday_dates = holiday_date_set(problem.holidays)
    pods_by_id = {p.id: p.name for p in problem.pods}
    active_employees = [e for e in problem.employees if e.active]

    emp_procs: dict[int, list] = defaultdict(list)
    for assign in problem.assignments:
        p = proc_by_id.get(assign.process_id)
        if p is not None:
            emp_procs[assign.employee_id].append(p)

    # Identify pods of employees currently assigned to target process/brand
    assigned_to_proc = {
        a.employee_id for a in problem.assignments if a.process_id == process_id
    }
    target_brand_emp_ids = {
        a.employee_id
        for a in problem.assignments
        if (p := proc_by_id.get(a.process_id)) is not None and p.brand_id == target_proc.brand_id
    }
    target_pod_ids = {
        e.pod_id
        for e in active_employees
        if e.id in (assigned_to_proc or target_brand_emp_ids) and e.pod_id is not None
    }

    entry_map = {(e.employee_id, e.date): e for e in entries}
    approved_leave_emps = {
        lv.employee_id
        for lv in problem.leaves
        if lv.status == "approved" and lv.start_date <= target_date <= lv.end_date
    }
    approved_compoff_emps = {
        co.employee_id
        for co in problem.comp_offs
        if co.status == "approved" and co.date == target_date
    }

    baseline_issues = validate(entries, problem, dates=dates)
    baseline_errors = [i for i in baseline_issues if i.severity == Severity.ERROR]
    baseline_sigs = {_issue_signature(i) for i in baseline_issues}

    candidates: list[BackupCandidate] = []
    for emp in active_employees:
        # Skip employees already actively working on this process on target_date
        cur_entry = entry_map.get((emp.id, target_date))
        cur_status = cur_entry.status.value if cur_entry else "UNSCHEDULED"

        if emp.id in assigned_to_proc and cur_status == RosterStatus.WORKING.value:
            continue
        # Never suggest someone on approved leave or approved comp-off
        if emp.id in approved_leave_emps or emp.id in approved_compoff_emps:
            continue
        if cur_status in {RosterStatus.LEAVE.value, RosterStatus.COMP_OFF.value}:
            continue

        operating_today = employee_operating_processes(
            emp.id, target_date, problem.processes, problem.assignments, holiday_dates
        )
        cur_procs_count = len(operating_today)
        cur_brands_count = len({p.brand_id for p in operating_today})

        # Check overload capacity before simulating
        same_brand = emp.id in target_brand_emp_ids
        same_skill = any(
            p.name.strip().lower() == target_proc.name.strip().lower()
            for p in emp_procs.get(emp.id, [])
        )
        same_pod = emp.pod_id in target_pod_ids

        needs_assignment = emp.id not in assigned_to_proc
        needs_status_change = cur_status != RosterStatus.WORKING.value

        sim_entries, sim_problem = apply_backup_simulation(
            entries, problem, emp.id, process_id, target_date
        )
        after_issues = validate(sim_entries, sim_problem, dates=dates)
        after_errors = [i for i in after_issues if i.severity == Severity.ERROR]
        after_sigs = {_issue_signature(i) for i in after_issues}

        new_issues = [
            i for i in after_issues if _issue_signature(i) not in baseline_sigs
        ]
        new_errors = [i for i in new_issues if i.severity == Severity.ERROR]
        resolved_count = max(0, len(baseline_errors) - len(after_errors))
        creates_new_gap = len(new_errors) > 0

        if not creates_new_gap and resolved_count > 0:
            impact = f"Clears {resolved_count} error(s), 0 new errors."
        elif not creates_new_gap:
            impact = "No new errors introduced."
        else:
            impact = f"Net errors {len(baseline_errors)} -> {len(after_errors)} (introduces {len(new_errors)} new error(s))."

        candidates.append(
            BackupCandidate(
                employee_id=emp.id,
                employee_name=emp.name,
                pod_id=emp.pod_id,
                pod_name=pods_by_id.get(emp.pod_id, "Unassigned"),
                same_pod=same_pod,
                same_brand=same_brand,
                same_skill=same_skill,
                current_status=cur_status,
                current_brands_count=cur_brands_count,
                current_processes_count=cur_procs_count,
                needs_assignment=needs_assignment,
                needs_status_change=needs_status_change,
                errors_before=len(baseline_errors),
                errors_after=len(after_errors),
                resolved_issues=resolved_count,
                new_issues=new_issues,
                creates_new_gap=creates_new_gap,
                impact_summary=impact,
            )
        )

    candidates.sort(
        key=lambda c: (
            1 if c.creates_new_gap else 0,  # (d) no new gaps first
            c.errors_after - c.errors_before,
            0 if c.same_pod else 1,  # same pod first, then other pods
            0 if c.same_brand else 1,  # (a) already assigned to same brand
            0 if c.same_skill else 1,  # (b) same process skills
            0 if not c.needs_status_change else 1,  # already WORKING / free vs WEEKLY_OFF
            c.current_processes_count,  # (c) lowest current workload
            c.current_brands_count,
            c.employee_id,
        )
    )
    return candidates[:limit]
