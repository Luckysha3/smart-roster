from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from engine.coverage import (
    employee_operating_processes,
    holiday_date_set,
    month_dates,
    required_coverage,
)
from engine.types import (
    CalendarType,
    CompOffData,
    EmployeeData,
    HolidayData,
    Issue,
    IssueType,
    LeaveData,
    ProcessData,
    RosterEntryData,
    RosterProblem,
    RosterStatus,
    Severity,
)

_WEEKDAY_NAMES = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

_STATUS_PHRASE = {
    RosterStatus.LEAVE: "on approved leave",
    RosterStatus.WEEKLY_OFF: "on weekly off",
    RosterStatus.HOLIDAY_OFF: "on holiday off",
    RosterStatus.COMP_OFF: "on comp-off",
}


def _fmt_date(target_date: date) -> str:
    return f"{target_date.strftime('%a')} {target_date.day} {target_date.strftime('%b')}"


def _fmt_weekdays(days: Sequence[int]) -> str:
    return "/".join(_WEEKDAY_NAMES[d] for d in days if 0 <= d <= 6)


def _index_leaves(
    leaves: Sequence[LeaveData],
    dates: Sequence[date],
) -> dict[tuple[int, date], LeaveData]:
    date_set = set(dates)
    approved: dict[tuple[int, date], LeaveData] = {}
    for leave in leaves:
        if leave.status != "approved":
            continue
        for day in date_set:
            if leave.start_date <= day <= leave.end_date:
                approved[(leave.employee_id, day)] = leave
    return approved


def _index_comp_offs(
    comp_offs: Sequence[CompOffData],
) -> tuple[dict[tuple[int, date], CompOffData], dict[int, list[CompOffData]]]:
    approved_by_day: dict[tuple[int, date], CompOffData] = {}
    by_emp: dict[int, list[CompOffData]] = defaultdict(list)
    for co in comp_offs:
        by_emp[co.employee_id].append(co)
        if co.status == "approved":
            approved_by_day[(co.employee_id, co.date)] = co
    return approved_by_day, by_emp


def _describe_unavailable(
    unavailable: list[tuple[EmployeeData, RosterStatus | None]],
    total_assigned: int,
) -> str:
    if total_assigned == 0:
        return "no active employees are assigned"
    if not unavailable:
        return "assigned staff are unavailable"
    if total_assigned == 1:
        emp, status = unavailable[0]
        phrase = _STATUS_PHRASE.get(status, "not scheduled") if status else "unscheduled"
        return f"only assignee {emp.name} is {phrase}"
    parts = [
        f"{emp.name} ({_STATUS_PHRASE.get(status, 'unscheduled') if status else 'unscheduled'})"
        for emp, status in unavailable
    ]
    return f"unavailable: {', '.join(parts)}"


def _check_coverage(
    dates: Sequence[date],
    problem: RosterProblem,
    active_employees: dict[int, EmployeeData],
    brands_by_id: dict[int, str],
    proc_assignees: dict[int, list[int]],
    single_resource_brands: set[int],
    entry_map: dict[tuple[int, date], RosterEntryData],
    holiday_dates: set[date],
    issues: list[Issue],
) -> None:
    for day in dates:
        day_label = _fmt_date(day)
        for proc in problem.processes:
            req = required_coverage(proc, day, holiday_dates)
            if req <= 0:
                continue

            brand_name = brands_by_id.get(proc.brand_id, f"Brand #{proc.brand_id}")
            assigned_ids = proc_assignees.get(proc.id, [])
            working_ids: list[int] = []
            unavailable: list[tuple[EmployeeData, RosterStatus | None]] = []

            for eid in assigned_ids:
                entry = entry_map.get((eid, day))
                status = entry.status if entry else None
                if status == RosterStatus.WORKING:
                    working_ids.append(eid)
                else:
                    unavailable.append((active_employees[eid], status))

            actual = len(working_ids)
            if actual >= req:
                continue

            reason = _describe_unavailable(unavailable, len(assigned_ids))
            person_word = "person" if req == 1 else "people"
            sole_emp = active_employees[assigned_ids[0]] if len(assigned_ids) == 1 else None

            if actual == 0:
                issues.append(
                    Issue(
                        severity=Severity.ERROR,
                        type=IssueType.NO_COVERAGE,
                        brand=brand_name,
                        process=proc.name,
                        employee=sole_emp.name if sole_emp else None,
                        date=day,
                        message=(
                            f"Brand {brand_name}, process {proc.name} requires {req} {person_word} "
                            f"on {day_label}; {reason}."
                        ),
                        suggested_fix=(
                            f"Assign a free backup from the same pod to cover {brand_name} ({proc.name}) "
                            f"on {day_label}, or reschedule a non-leave weekly off."
                        ),
                        brand_id=proc.brand_id,
                        process_id=proc.id,
                        employee_id=sole_emp.id if sole_emp else None,
                    )
                )
            else:
                issues.append(
                    Issue(
                        severity=Severity.ERROR,
                        type=IssueType.UNDER_STAFFED,
                        brand=brand_name,
                        process=proc.name,
                        employee=None,
                        date=day,
                        message=(
                            f"Brand {brand_name}, process {proc.name} requires {req} {person_word} "
                            f"on {day_label}, but only {actual} working; {reason}."
                        ),
                        suggested_fix=(
                            f"Assign {req - actual} additional backup(s) for {brand_name} ({proc.name}) "
                            f"on {day_label}."
                        ),
                        brand_id=proc.brand_id,
                        process_id=proc.id,
                    )
                )

            if proc.brand_id in single_resource_brands and sole_emp is not None:
                sole_status = entry_map.get((sole_emp.id, day))
                status_val = sole_status.status if sole_status else None
                if status_val in {
                    RosterStatus.WEEKLY_OFF,
                    RosterStatus.LEAVE,
                    RosterStatus.HOLIDAY_OFF,
                    RosterStatus.COMP_OFF,
                }:
                    phrase = _STATUS_PHRASE[status_val]
                    issues.append(
                        Issue(
                            severity=Severity.ERROR,
                            type=IssueType.SINGLE_POINT_OF_FAILURE,
                            brand=brand_name,
                            process=proc.name,
                            employee=sole_emp.name,
                            date=day,
                            message=(
                                f"Single-point-of-failure: {brand_name} has only 1 assigned employee "
                                f"({sole_emp.name}), who is {phrase} on {day_label} when {proc.name} operates."
                            ),
                            suggested_fix=(
                                f"Cross-train or assign a pod backup for {brand_name} on {day_label}."
                            ),
                            brand_id=proc.brand_id,
                            process_id=proc.id,
                            employee_id=sole_emp.id,
                        )
                    )

            for emp, status in unavailable:
                if status in {RosterStatus.LEAVE, RosterStatus.COMP_OFF, RosterStatus.WEEKLY_OFF}:
                    phrase = _STATUS_PHRASE[status]
                    issues.append(
                        Issue(
                            severity=Severity.ERROR,
                            type=IssueType.LEAVE_VS_COVERAGE,
                            brand=brand_name,
                            process=proc.name,
                            employee=emp.name,
                            date=day,
                            message=(
                                f"{emp.name} is {phrase} on {day_label}, leaving {brand_name} "
                                f"({proc.name}) below required staffing ({actual}/{req})."
                            ),
                            suggested_fix=(
                                "Reschedule weekly off to a closed day or assign a backup."
                                if status == RosterStatus.WEEKLY_OFF
                                else f"Assign a backup to cover {emp.name}'s shift on {day_label}."
                            ),
                            brand_id=proc.brand_id,
                            process_id=proc.id,
                            employee_id=emp.id,
                        )
                    )


def _check_leave_and_compoff_respect(
    dates: Sequence[date],
    active_employees: dict[int, EmployeeData],
    entry_map: dict[tuple[int, date], RosterEntryData],
    approved_leaves: dict[tuple[int, date], LeaveData],
    approved_comp_offs: dict[tuple[int, date], CompOffData],
    issues: list[Issue],
) -> None:
    for eid, emp in active_employees.items():
        for day in dates:
            entry = entry_map.get((eid, day))
            if entry is None or entry.status != RosterStatus.WORKING:
                continue
            day_label = _fmt_date(day)
            if (eid, day) in approved_leaves:
                issues.append(
                    Issue(
                        severity=Severity.ERROR,
                        type=IssueType.LEAVE_VS_COVERAGE,
                        brand=None,
                        process=None,
                        employee=emp.name,
                        date=day,
                        message=(
                            f"{emp.name} is scheduled WORKING on {day_label} despite having an approved leave."
                        ),
                        suggested_fix=f"Set {emp.name}'s status on {day_label} to LEAVE and arrange backup.",
                        employee_id=eid,
                    )
                )
            if (eid, day) in approved_comp_offs:
                issues.append(
                    Issue(
                        severity=Severity.ERROR,
                        type=IssueType.LEAVE_VS_COVERAGE,
                        brand=None,
                        process=None,
                        employee=emp.name,
                        date=day,
                        message=(
                            f"{emp.name} is scheduled WORKING on {day_label} despite having an approved comp-off."
                        ),
                        suggested_fix=f"Set {emp.name}'s status on {day_label} to COMP_OFF and arrange backup.",
                        employee_id=eid,
                    )
                )


def _has_compoff_entitlement(
    holiday_day: date,
    comp_offs: list[CompOffData],
    consumed_ids: set[int],
) -> bool:
    iso = holiday_day.isoformat()
    valid_statuses = {"approved", "earned", "available", "pending"}
    # Prefer an explicit tag in reason first
    for co in comp_offs:
        if co.id in consumed_ids or co.status not in valid_statuses:
            continue
        if iso in (co.reason or ""):
            consumed_ids.add(co.id)
            return True
    # Otherwise match any unconsumed future/same-day earned or approved comp-off
    for co in sorted(comp_offs, key=lambda c: c.date):
        if co.id in consumed_ids or co.status not in valid_statuses:
            continue
        if co.date >= holiday_day:
            consumed_ids.add(co.id)
            return True
    return False


def _check_holidays(
    dates: Sequence[date],
    problem: RosterProblem,
    active_employees: dict[int, EmployeeData],
    emp_procs: dict[int, list[ProcessData]],
    entry_map: dict[tuple[int, date], RosterEntryData],
    holiday_map: dict[date, HolidayData],
    comp_offs_by_emp: dict[int, list[CompOffData]],
    issues: list[Issue],
) -> None:
    holiday_dates = set(holiday_map.keys())
    consumed_compoff_ids: set[int] = set()

    for day in dates:
        if day not in holiday_map:
            continue
        holiday = holiday_map[day]
        day_label = _fmt_date(day)
        for eid, emp in active_employees.items():
            entry = entry_map.get((eid, day))
            if entry is None or entry.status != RosterStatus.WORKING:
                continue

            all_365_procs = [
                p
                for p in emp_procs.get(eid, [])
                if CalendarType(p.calendar_type) == CalendarType.ALL_365
                and required_coverage(p, day, holiday_dates) > 0
            ]
            if not all_365_procs:
                issues.append(
                    Issue(
                        severity=Severity.ERROR,
                        type=IssueType.HOLIDAY_WORK_NO_COMPOFF,
                        brand=None,
                        process=None,
                        employee=emp.name,
                        date=day,
                        message=(
                            f"{emp.name} is scheduled WORKING on public holiday {holiday.name} "
                            f"({day_label}), but none of their assigned processes operate on holidays."
                        ),
                        suggested_fix=f"Change {emp.name}'s status on {day_label} to HOLIDAY_OFF.",
                        employee_id=eid,
                    )
                )
            elif not _has_compoff_entitlement(
                day, comp_offs_by_emp.get(eid, []), consumed_compoff_ids
            ):
                issues.append(
                    Issue(
                        severity=Severity.ERROR,
                        type=IssueType.HOLIDAY_WORK_NO_COMPOFF,
                        brand=None,
                        process=all_365_procs[0].name,
                        employee=emp.name,
                        date=day,
                        message=(
                            f"{emp.name} works on public holiday {holiday.name} ({day_label}) "
                            f"for {all_365_procs[0].name}, but has no comp-off entitlement recorded."
                        ),
                        suggested_fix=f"Grant a comp-off entitlement for {emp.name} after {day_label}.",
                        process_id=all_365_procs[0].id,
                        employee_id=eid,
                    )
                )


def _check_overload(
    dates: Sequence[date],
    problem: RosterProblem,
    active_employees: dict[int, EmployeeData],
    entry_map: dict[tuple[int, date], RosterEntryData],
    holiday_dates: set[date],
    issues: list[Issue],
) -> None:
    alloc_lookup = {
        (a.employee_id, a.process_id): a.allocation_pct for a in problem.assignments
    }
    rules = problem.rules

    for eid, emp in active_employees.items():
        for day in dates:
            entry = entry_map.get((eid, day))
            if entry is None or entry.status != RosterStatus.WORKING:
                continue

            active_procs = employee_operating_processes(
                eid, day, problem.processes, problem.assignments, holiday_dates
            )
            if not active_procs:
                continue

            proc_count = len(active_procs)
            brand_count = len({p.brand_id for p in active_procs})
            alloc_values = [
                alloc_lookup[(eid, p.id)]
                for p in active_procs
                if alloc_lookup.get((eid, p.id)) is not None
            ]
            alloc_sum = sum(alloc_values)

            reasons: list[str] = []
            if proc_count > rules.max_processes_per_day:
                reasons.append(
                    f"{proc_count} active processes (limit {rules.max_processes_per_day})"
                )
            if brand_count > rules.max_brands_per_day:
                reasons.append(
                    f"{brand_count} brands (limit {rules.max_brands_per_day})"
                )
            if alloc_sum > 100.0 + 1e-6:
                reasons.append(f"{alloc_sum:.0f}% combined allocation (>100%)")

            if reasons:
                day_label = _fmt_date(day)
                issues.append(
                    Issue(
                        severity=Severity.ERROR,
                        type=IssueType.OVERLOAD,
                        brand=None,
                        process=None,
                        employee=emp.name,
                        date=day,
                        message=(
                            f"{emp.name} is overloaded on {day_label}: {', '.join(reasons)}."
                        ),
                        suggested_fix=(
                            f"Reassign one or more processes from {emp.name} to another team member."
                        ),
                        employee_id=eid,
                    )
                )


def _check_consecutive_days(
    dates: Sequence[date],
    problem: RosterProblem,
    active_employees: dict[int, EmployeeData],
    emp_procs: dict[int, list[ProcessData]],
    proc_assignees: dict[int, list[int]],
    entry_map: dict[tuple[int, date], RosterEntryData],
    holiday_dates: set[date],
    max_consecutive: int,
    prior_working_streak: dict[int, int],
    issues: list[Issue],
) -> None:
    for eid, emp in active_employees.items():
        prior = prior_working_streak.get(eid, 0)
        streak = prior
        streak_start: date | None = (
            dates[0] - timedelta(days=prior) if prior > 0 and dates else None
        )
        violation_anchor: date | None = None
        peak_streak = 0

        def _is_stretch_unavoidable(start_d: date, end_d: date) -> bool:
            """Check whether every day in the in-month portion of the stretch was locked or required for coverage."""
            in_month_days = [d for d in dates if start_d <= d <= end_d]
            if not in_month_days:
                return False
            for d in in_month_days:
                ent = entry_map.get((eid, d))
                if ent is not None and ent.locked:
                    continue
                # Can this employee take `d` off without dropping any process below required coverage?
                drops_any = False
                for proc in emp_procs.get(eid, []):
                    req = required_coverage(proc, d, holiday_dates)
                    if req <= 0:
                        continue
                    working_cnt = sum(
                        1
                        for aid in proc_assignees.get(proc.id, [])
                        if (a_ent := entry_map.get((aid, d))) is not None
                        and a_ent.status == RosterStatus.WORKING
                    )
                    if working_cnt - 1 < req:
                        drops_any = True
                        break
                if not drops_any:
                    return False
            return True

        def _flush_streak(end_day: date | None) -> None:
            if violation_anchor is not None and end_day is not None and streak_start is not None:
                unavoidable = _is_stretch_unavoidable(streak_start, end_day)
                reason_suffix = (
                    " (unavoidable without dropping mandatory coverage or overriding locked cells)"
                    if unavoidable
                    else ""
                )
                issues.append(
                    Issue(
                        severity=Severity.ERROR,
                        type=IssueType.CONSECUTIVE_DAYS_EXCEEDED,
                        brand=None,
                        process=None,
                        employee=emp.name,
                        date=violation_anchor,
                        message=(
                            f"{emp.name} is scheduled for {peak_streak} consecutive working days "
                            f"({_fmt_date(streak_start)} to {_fmt_date(end_day)}), "
                            f"exceeding the limit of {max_consecutive}{reason_suffix}."
                        ),
                        suggested_fix=(
                            f"Assign a backup to relieve {emp.name} during {_fmt_date(streak_start)}–{_fmt_date(end_day)}."
                            if unavoidable
                            else f"Insert a WEEKLY_OFF for {emp.name} within the stretch around {_fmt_date(violation_anchor)}."
                        ),
                        employee_id=eid,
                    )
                )

        prev_day: date | None = None
        for day in dates:
            entry = entry_map.get((eid, day))
            if entry is not None and entry.status == RosterStatus.WORKING:
                if streak == 0:
                    streak_start = day
                streak += 1
                if streak > max_consecutive:
                    if violation_anchor is None:
                        violation_anchor = day
                    peak_streak = streak
                prev_day = day
            else:
                _flush_streak(prev_day)
                streak = 0
                streak_start = None
                violation_anchor = None
                peak_streak = 0
                prev_day = day

        _flush_streak(prev_day)


def _check_weekly_offs_and_preferences(
    dates: Sequence[date],
    active_employees: dict[int, EmployeeData],
    entry_map: dict[tuple[int, date], RosterEntryData],
    issues: list[Issue],
) -> None:
    weeks: dict[tuple[int, int], list[date]] = defaultdict(list)
    for day in dates:
        iso_year, iso_week, _ = day.isocalendar()
        weeks[(iso_year, iso_week)].append(day)

    for eid, emp in active_employees.items():
        expected = max(0, emp.weekly_off_count)
        pref_days = set(emp.preferred_off_days or ())

        for week_dates in weeks.values():
            weekly_offs = [
                d
                for d in week_dates
                if (entry := entry_map.get((eid, d))) is not None
                and entry.status == RosterStatus.WEEKLY_OFF
            ]
            working_days = [
                d
                for d in week_dates
                if (entry := entry_map.get((eid, d))) is not None
                and entry.status == RosterStatus.WORKING
            ]
            excused_days = [
                d
                for d in week_dates
                if (entry := entry_map.get((eid, d))) is not None
                and entry.status
                in {RosterStatus.LEAVE, RosterStatus.HOLIDAY_OFF, RosterStatus.COMP_OFF}
            ]

            week_label = f"{_fmt_date(week_dates[0])} – {_fmt_date(week_dates[-1])}"
            is_full_week = len(week_dates) == 7

            if is_full_week:
                all_excused = len(working_days) == 0 and len(excused_days) == 7
                if not all_excused:
                    if len(weekly_offs) < expected:
                        issues.append(
                            Issue(
                                severity=Severity.ERROR,
                                type=IssueType.WEEKLY_OFF_MISSING,
                                brand=None,
                                process=None,
                                employee=emp.name,
                                date=week_dates[-1],
                                message=(
                                    f"{emp.name} has {len(weekly_offs)} weekly off(s) in week "
                                    f"{week_label}, below configured {expected}."
                                ),
                                suggested_fix=f"Schedule {expected - len(weekly_offs)} weekly off(s) for {emp.name} in that week.",
                                employee_id=eid,
                            )
                        )
                    elif len(weekly_offs) > expected:
                        issues.append(
                            Issue(
                                severity=Severity.WARNING,
                                type=IssueType.WEEKLY_OFF_EXCESS,
                                brand=None,
                                process=None,
                                employee=emp.name,
                                date=weekly_offs[-1],
                                message=(
                                    f"{emp.name} has {len(weekly_offs)} weekly offs in week "
                                    f"{week_label}, exceeding configured {expected}."
                                ),
                                suggested_fix=f"Convert extra weekly off(s) for {emp.name} to WORKING if needed.",
                                employee_id=eid,
                            )
                        )
            else:
                if len(weekly_offs) > expected:
                    issues.append(
                        Issue(
                            severity=Severity.WARNING,
                            type=IssueType.WEEKLY_OFF_EXCESS,
                            brand=None,
                            process=None,
                            employee=emp.name,
                            date=weekly_offs[-1],
                            message=(
                                f"{emp.name} has {len(weekly_offs)} weekly offs in partial week "
                                f"{week_label}, exceeding configured {expected}."
                            ),
                            suggested_fix=f"Reduce weekly offs to at most {expected}.",
                            employee_id=eid,
                        )
                    )
                elif expected > 0 and len(working_days) > (7 - expected) and len(weekly_offs) < expected:
                    issues.append(
                        Issue(
                            severity=Severity.ERROR,
                            type=IssueType.WEEKLY_OFF_MISSING,
                            brand=None,
                            process=None,
                            employee=emp.name,
                            date=week_dates[-1],
                            message=(
                                f"{emp.name} is working {len(working_days)} days with {len(weekly_offs)} "
                                f"weekly off(s) in partial week {week_label} (expected {expected})."
                            ),
                            suggested_fix=f"Schedule a weekly off for {emp.name} in {week_label}.",
                            employee_id=eid,
                        )
                    )

            if pref_days and weekly_offs:
                pref_in_week = any(d.weekday() in pref_days for d in week_dates)
                matched_pref = any(d.weekday() in pref_days for d in weekly_offs)
                if pref_in_week and not matched_pref:
                    actual_str = ", ".join(_fmt_date(d) for d in weekly_offs)
                    issues.append(
                        Issue(
                            severity=Severity.WARNING,
                            type=IssueType.PREFERENCE_VIOLATED,
                            brand=None,
                            process=None,
                            employee=emp.name,
                            date=weekly_offs[0],
                            message=(
                                f"{emp.name} prefers weekly off on {_fmt_weekdays(sorted(pref_days))}, "
                                f"but was assigned {actual_str}."
                            ),
                            suggested_fix="Keep as-is if required for mandatory coverage, or swap with a pod-mate.",
                            employee_id=eid,
                        )
                    )


def validate(
    entries: Sequence[RosterEntryData],
    problem: RosterProblem,
    dates: Sequence[date] | None = None,
    prior_working_streak: dict[int, int] | None = None,
) -> list[Issue]:
    """Validate a monthly roster against all hard and soft scheduling constraints."""
    eval_dates = sorted(dates) if dates is not None else month_dates(problem.month)
    if not eval_dates:
        return []

    active_employees = {e.id: e for e in problem.employees if e.active}
    brands_by_id = {b.id: b.name for b in problem.brands}
    proc_by_id = {p.id: p for p in problem.processes}

    proc_assignees: dict[int, list[int]] = defaultdict(list)
    emp_procs: dict[int, list[ProcessData]] = defaultdict(list)
    brand_assignees: dict[int, set[int]] = defaultdict(set)

    for assign in problem.assignments:
        if assign.employee_id not in active_employees:
            continue
        proc = proc_by_id.get(assign.process_id)
        if proc is None:
            continue
        if assign.employee_id not in proc_assignees[proc.id]:
            proc_assignees[proc.id].append(assign.employee_id)
        if proc not in emp_procs[assign.employee_id]:
            emp_procs[assign.employee_id].append(proc)
        brand_assignees[proc.brand_id].add(assign.employee_id)

    single_resource_brands = {
        bid for bid, emp_ids in brand_assignees.items() if len(emp_ids) == 1
    }

    entry_map: dict[tuple[int, date], RosterEntryData] = {
        (e.employee_id, e.date): e for e in entries
    }

    holiday_map = {
        h.date: h for h in problem.holidays if h.scope == "company-wide"
    }
    holiday_dates = holiday_date_set(problem.holidays)
    approved_leaves = _index_leaves(problem.leaves, eval_dates)
    approved_comp_offs, comp_offs_by_emp = _index_comp_offs(problem.comp_offs)

    issues: list[Issue] = []

    _check_coverage(
        eval_dates,
        problem,
        active_employees,
        brands_by_id,
        proc_assignees,
        single_resource_brands,
        entry_map,
        holiday_dates,
        issues,
    )
    _check_leave_and_compoff_respect(
        eval_dates,
        active_employees,
        entry_map,
        approved_leaves,
        approved_comp_offs,
        issues,
    )
    _check_holidays(
        eval_dates,
        problem,
        active_employees,
        emp_procs,
        entry_map,
        holiday_map,
        comp_offs_by_emp,
        issues,
    )
    _check_overload(
        eval_dates,
        problem,
        active_employees,
        entry_map,
        holiday_dates,
        issues,
    )
    effective_prior = (
        prior_working_streak
        if prior_working_streak is not None
        else problem.prior_working_streak
    )
    _check_consecutive_days(
        eval_dates,
        problem,
        active_employees,
        emp_procs,
        proc_assignees,
        entry_map,
        holiday_dates,
        problem.rules.max_consecutive_working_days,
        effective_prior,
        issues,
    )
    _check_weekly_offs_and_preferences(
        eval_dates,
        active_employees,
        entry_map,
        issues,
    )

    severity_rank = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}
    issues.sort(
        key=lambda i: (
            severity_rank[i.severity],
            i.date or date.min,
            i.brand or "",
            i.process or "",
            i.employee or "",
            i.type.value,
        )
    )
    return issues


COVERAGE_GAP_TYPES = frozenset(
    {
        IssueType.NO_COVERAGE,
        IssueType.UNDER_STAFFED,
        IssueType.LEAVE_VS_COVERAGE,
        IssueType.SINGLE_POINT_OF_FAILURE,
    }
)


@dataclass(frozen=True)
class IssueGroup:
    is_coverage_gap: bool
    severity: Severity
    type: str
    brand: str | None
    process: str | None
    employee: str | None
    date: date | None
    summary: str
    causes: list[str] = field(default_factory=list)
    suggested_fix: str = ""
    brand_id: int | None = None
    process_id: int | None = None
    employee_id: int | None = None
    issues: list[Issue] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "is_coverage_gap": self.is_coverage_gap,
            "severity": self.severity.value,
            "type": self.type,
            "brand": self.brand,
            "process": self.process,
            "employee": self.employee,
            "date": self.date.isoformat() if self.date else None,
            "summary": self.summary,
            "causes": self.causes,
            "suggested_fix": self.suggested_fix,
            "brand_id": self.brand_id,
            "process_id": self.process_id,
            "employee_id": self.employee_id,
            "raw_count": len(self.issues),
            "issues": [i.to_dict() for i in self.issues],
        }


def _extract_gap_cause(issue: Issue, entry_status: RosterStatus | None = None) -> str:
    if issue.type == IssueType.SINGLE_POINT_OF_FAILURE:
        return "Single point of failure (only 1 assigned employee)"
    if issue.type == IssueType.LEAVE_VS_COVERAGE and issue.employee:
        if entry_status == RosterStatus.WEEKLY_OFF or "weekly off" in issue.message.lower():
            return f"Weekly off of {issue.employee}"
        if entry_status == RosterStatus.LEAVE or "approved leave" in issue.message.lower():
            return f"Approved leave of {issue.employee}"
        if entry_status == RosterStatus.COMP_OFF or "comp-off" in issue.message.lower():
            return f"Comp-off of {issue.employee}"
        return f"Absence of {issue.employee}"
    if "no active employees are assigned" in issue.message.lower():
        return "No active employees assigned to this process"
    return issue.message


def group_issues(
    issues: Sequence[Issue],
    problem: RosterProblem | None = None,
    entries: Sequence[RosterEntryData] | None = None,
) -> list[IssueGroup]:
    """Group coverage-gap issues by (brand, process, date) into unified Coverage Gap cards,
    keeping non-coverage issues as individual rows while retaining every original issue.
    """
    proc_by_id = {p.id: p for p in problem.processes} if problem else {}
    pods_by_id = {p.id: p.name for p in problem.pods} if problem else {}
    active_emps = {e.id: e for e in problem.employees if e.active} if problem else {}
    holiday_dates = holiday_date_set(problem.holidays) if problem else set()
    entry_map = {(e.employee_id, e.date): e for e in entries} if entries else {}

    proc_assignees: dict[int, list[int]] = defaultdict(list)
    if problem:
        for assign in problem.assignments:
            if assign.employee_id in active_emps:
                proc_assignees[assign.process_id].append(assign.employee_id)

    gap_buckets: dict[tuple[str, str, date], list[Issue]] = defaultdict(list)
    standalone: list[IssueGroup] = []

    for issue in issues:
        if (
            issue.type in COVERAGE_GAP_TYPES
            and issue.brand is not None
            and issue.process is not None
            and issue.date is not None
        ):
            gap_buckets[(issue.brand, issue.process, issue.date)].append(issue)
        else:
            standalone.append(
                IssueGroup(
                    is_coverage_gap=False,
                    severity=issue.severity,
                    type=issue.type.value,
                    brand=issue.brand,
                    process=issue.process,
                    employee=issue.employee,
                    date=issue.date,
                    summary=issue.message,
                    causes=[],
                    suggested_fix=issue.suggested_fix,
                    brand_id=issue.brand_id,
                    process_id=issue.process_id,
                    employee_id=issue.employee_id,
                    issues=[issue],
                )
            )

    grouped: list[IssueGroup] = []
    severity_rank = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}

    for (brand_name, proc_name, gap_date), bucket in gap_buckets.items():
        primary = next(
            (i for i in bucket if i.type in {IssueType.NO_COVERAGE, IssueType.UNDER_STAFFED}),
            bucket[0],
        )
        group_sev = min(bucket, key=lambda i: severity_rank[i.severity]).severity
        proc_id = next((i.process_id for i in bucket if i.process_id is not None), None)
        brand_id = next((i.brand_id for i in bucket if i.brand_id is not None), None)
        emp_id = next((i.employee_id for i in bucket if i.employee_id is not None), None)
        emp_name = next((i.employee for i in bucket if i.employee is not None), None)

        # Build concise one-line summary: "<Brand> <Process> has X of Y required staff on <Date>"
        summary = primary.message
        if proc_id is not None and proc_id in proc_by_id and entries is not None:
            proc_obj = proc_by_id[proc_id]
            req = required_coverage(proc_obj, gap_date, holiday_dates)
            act = sum(
                1
                for eid in proc_assignees.get(proc_id, [])
                if (ent := entry_map.get((eid, gap_date))) is not None
                and ent.status == RosterStatus.WORKING
            )
            summary = (
                f"{brand_name} {proc_name} has {act} of {req} required staff "
                f"on {_fmt_date(gap_date)}"
            )

        # Deduplicated human-readable causes
        causes: list[str] = []
        seen_causes: set[str] = set()
        for iss in bucket:
            if iss.type in {IssueType.NO_COVERAGE, IssueType.UNDER_STAFFED} and len(bucket) > 1:
                # Specific cause comes from LEAVE_VS_COVERAGE / SINGLE_POINT_OF_FAILURE unless unassigned
                if "no active employees are assigned" not in iss.message.lower():
                    continue
            ent = entry_map.get((iss.employee_id, gap_date)) if iss.employee_id else None
            cause = _extract_gap_cause(iss, ent.status if ent else None)
            if cause not in seen_causes:
                seen_causes.add(cause)
                causes.append(cause)

        if not causes:
            causes.append(primary.message)

        # Check pod backup availability if problem & entries are supplied
        if problem is not None and entries is not None and proc_id is not None:
            assigned_ids = set(proc_assignees.get(proc_id, []))
            target_pods = {
                active_emps[eid].pod_id
                for eid in assigned_ids
                if eid in active_emps and active_emps[eid].pod_id is not None
            }
            if target_pods:
                free_in_pod = False
                for eid, emp in active_emps.items():
                    if emp.pod_id not in target_pods or eid in assigned_ids:
                        continue
                    ent = entry_map.get((eid, gap_date))
                    if ent is None or ent.status != RosterStatus.WORKING:
                        continue
                    active_today = employee_operating_processes(
                        eid, gap_date, problem.processes, problem.assignments, holiday_dates
                    )
                    brands_today = {p.brand_id for p in active_today}
                    if (
                        len(active_today) < problem.rules.max_processes_per_day
                        and len(brands_today) < problem.rules.max_brands_per_day
                    ):
                        free_in_pod = True
                        break
                if not free_in_pod:
                    pod_labels = ", ".join(pods_by_id.get(pid, "Pod") for pid in sorted(target_pods))
                    no_backup_note = f"No free backup in {pod_labels}"
                    if no_backup_note not in seen_causes:
                        seen_causes.add(no_backup_note)
                        causes.append(no_backup_note)

        grouped.append(
            IssueGroup(
                is_coverage_gap=True,
                severity=group_sev,
                type="COVERAGE_GAP",
                brand=brand_name,
                process=proc_name,
                employee=emp_name,
                date=gap_date,
                summary=summary,
                causes=causes,
                suggested_fix=primary.suggested_fix,
                brand_id=brand_id,
                process_id=proc_id,
                employee_id=emp_id,
                issues=list(bucket),
            )
        )

    all_groups = grouped + standalone
    all_groups.sort(
        key=lambda g: (
            severity_rank[g.severity],
            g.date or date.min,
            g.brand or "",
            g.process or "",
            g.employee or "",
            g.type,
        )
    )
    return all_groups

