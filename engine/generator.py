from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import combinations

from engine.coverage import (
    employee_has_holiday_work_duty,
    holiday_date_set,
    month_dates,
    required_coverage,
)
from engine.types import (
    CalendarType,
    CompOffData,
    EmployeeData,
    Issue,
    ProcessData,
    RosterEntryData,
    RosterProblem,
    RosterStatus,
    Severity,
)
from engine.validator import validate


@dataclass
class GenerationResult:
    entries: list[RosterEntryData]
    issues: list[Issue]
    feasible: bool
    auto_granted_comp_offs: list[CompOffData] = field(default_factory=list)


def _group_weeks(dates: Sequence[date]) -> list[list[date]]:
    weeks: dict[tuple[int, int], list[date]] = defaultdict(list)
    for d in dates:
        iso_year, iso_week, _ = d.isocalendar()
        weeks[(iso_year, iso_week)].append(d)
    return [weeks[k] for k in sorted(weeks.keys())]


def _add_costs(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[int, ...]:
    return tuple(x + y for x, y in zip(a, b))


def _build_fixed_grid(
    problem: RosterProblem,
    dates: Sequence[date],
    existing_entries: Sequence[RosterEntryData] | None,
    preserve_locked: bool,
) -> tuple[
    dict[tuple[int, date], RosterStatus],
    set[tuple[int, date]],
    dict[tuple[int, date], RosterEntryData],
]:
    active_employees = [e for e in problem.employees if e.active]
    holiday_dates = holiday_date_set(problem.holidays)

    locked_map: dict[tuple[int, date], RosterEntryData] = {}
    if preserve_locked and existing_entries:
        for entry in existing_entries:
            if entry.locked:
                locked_map[(entry.employee_id, entry.date)] = entry

    approved_leave_days: set[tuple[int, date]] = set()
    date_set = set(dates)
    for lv in problem.leaves:
        if lv.status != "approved":
            continue
        for d in date_set:
            if lv.start_date <= d <= lv.end_date:
                approved_leave_days.add((lv.employee_id, d))

    approved_compoff_days: set[tuple[int, date]] = {
        (co.employee_id, co.date)
        for co in problem.comp_offs
        if co.status == "approved"
    }

    grid: dict[tuple[int, date], RosterStatus] = {}
    fixed_cells: set[tuple[int, date]] = set()

    for emp in active_employees:
        for d in dates:
            key = (emp.id, d)
            if key in locked_map:
                grid[key] = locked_map[key].status
                fixed_cells.add(key)
                continue

            if key in approved_leave_days:
                grid[key] = RosterStatus.LEAVE
                fixed_cells.add(key)
            elif key in approved_compoff_days:
                grid[key] = RosterStatus.COMP_OFF
                fixed_cells.add(key)
            elif d in holiday_dates and not employee_has_holiday_work_duty(
                emp.id, d, problem.processes, problem.assignments, holiday_dates
            ):
                grid[key] = RosterStatus.HOLIDAY_OFF
                fixed_cells.add(key)
            else:
                grid[key] = RosterStatus.WORKING

    return grid, fixed_cells, locked_map


def _employee_constraint_priority(
    emp: EmployeeData,
    emp_procs: dict[int, list[ProcessData]],
    proc_assignees: dict[int, list[int]],
) -> tuple[int, int, int, int, int]:
    """Lower tuple sorts first (most constrained employees scheduled first)."""
    procs = emp_procs.get(emp.id, [])
    if not procs:
        return (3, 0, 0, 0, emp.id)

    is_sole_owner = any(len(proc_assignees.get(p.id, [])) == 1 for p in procs)
    has_all_365 = any(CalendarType(p.calendar_type) == CalendarType.ALL_365 for p in procs)
    min_team_size = min(len(proc_assignees.get(p.id, [])) for p in procs)

    tier = 0 if is_sole_owner else 1
    return (tier, min_team_size, 0 if has_all_365 else 1, -len(procs), emp.id)


def _day_drop_cost(
    emp_id: int,
    day: date,
    emp_procs: dict[int, list[ProcessData]],
    proc_assignees: dict[int, list[int]],
    req_matrix: dict[tuple[int, date], int],
    grid: dict[tuple[int, date], RosterStatus],
) -> tuple[int, int]:
    """Return (processes_dropped_below_min_staff, total_operating_required_on_day)."""
    dropped = 0
    total_req = 0
    for proc in emp_procs.get(emp_id, []):
        req = req_matrix.get((proc.id, day), 0)
        if req <= 0:
            continue
        total_req += req
        other_working = sum(
            1
            for eid in proc_assignees.get(proc.id, [])
            if eid != emp_id and grid.get((eid, day)) == RosterStatus.WORKING
        )
        if other_working < req:
            dropped += 1
    return dropped, total_req


def _optimize_employee_weekly_offs(
    emp: EmployeeData,
    weeks: Sequence[list[date]],
    emp_procs: dict[int, list[ProcessData]],
    proc_assignees: dict[int, list[int]],
    req_matrix: dict[tuple[int, date], int],
    grid: dict[tuple[int, date], RosterStatus],
    fixed_cells: set[tuple[int, date]],
    max_consecutive: int,
    initial_streak: int,
) -> None:
    """Exact month-wide DP to place `emp`'s unlocked WEEKLY_OFFs across all weeks jointly.

    Guarantees <= max_consecutive working days across week and month boundaries whenever
    feasible without breaking mandatory coverage, while respecting locked cells, leaves,
    holidays, comp-offs, and soft preferences.
    """
    # Reset any previously auto-placed WEEKLY_OFFs for this employee back to WORKING
    for week_dates in weeks:
        for d in week_dates:
            if (emp.id, d) not in fixed_cells:
                grid[(emp.id, d)] = RosterStatus.WORKING

    expected = max(0, emp.weekly_off_count)
    if expected == 0:
        return

    pref_days = set(emp.preferred_off_days or ())

    # Precompute day coverage impact (assuming all other employees remain as in `grid`)
    day_drop: dict[date, int] = {}
    day_req: dict[date, int] = {}
    for week_dates in weeks:
        for d in week_dates:
            dropped, total_req = _day_drop_cost(
                emp.id, d, emp_procs, proc_assignees, req_matrix, grid
            )
            day_drop[d] = dropped
            day_req[d] = total_req

    # Build candidate off-day combos per week
    week_combos: list[list[tuple[date, ...]]] = []
    for week_dates in weeks:
        locked_offs = sum(
            1
            for d in week_dates
            if (emp.id, d) in fixed_cells
            and grid[(emp.id, d)] == RosterStatus.WEEKLY_OFF
        )
        unlocked_days = [
            d
            for d in week_dates
            if (emp.id, d) not in fixed_cells
            and grid[(emp.id, d)] == RosterStatus.WORKING
        ]
        all_excused = len(week_dates) == 7 and all(
            grid[(emp.id, d)]
            in {RosterStatus.LEAVE, RosterStatus.HOLIDAY_OFF, RosterStatus.COMP_OFF}
            for d in week_dates
        )

        if all_excused or not unlocked_days:
            week_combos.append([()])
            continue

        need = max(0, expected - locked_offs)
        if len(week_dates) >= 6:
            k_exact = min(need, len(unlocked_days))
            allowed_ks = [k_exact]
        else:
            # Partial week (<6 days): allow 0..need offs so cross-week/month streaks stay <= max_consecutive
            max_k = min(need, len(unlocked_days))
            allowed_ks = list(range(0, max_k + 1))

        combos: list[tuple[date, ...]] = []
        for k in allowed_ks:
            combos.extend(combinations(unlocked_days, k))
        week_combos.append(combos or [()])

    # DP state: (trailing_streak, worked_prev_sunday) -> (cost_tuple, prev_state, chosen_combo)
    # Cost tuple:
    # (0) coverage_gaps: days/processes dropped below required staffing
    # (1) streak_excess_days: days where consecutive WORKING > max_consecutive
    # (2) nonzero_req_offs: prefer placing offs on closed/zero-req days
    # (3) pref_violations: weeks where preferred_off_days existed in week but wasn't picked
    # (4) back_to_back_weekend: worked Sunday two weeks in a row
    # (5) partial_week_offs: avoid unnecessary offs in <6 day partial weeks when streak <= max_consecutive
    # (6) sunday_worked_count: balance Sunday work fairness
    zero_cost = (0, 0, 0, 0, 0, 0, 0)
    dp_layers: list[dict[tuple[int, int], tuple[tuple[int, ...], tuple[int, int] | None, tuple[date, ...]]]] = []
    cur_layer: dict[tuple[int, int], tuple[tuple[int, ...], tuple[int, int] | None, tuple[date, ...]]] = {
        (initial_streak, 0): (zero_cost, None, ())
    }

    for w_idx, week_dates in enumerate(weeks):
        next_layer: dict[tuple[int, int], tuple[tuple[int, ...], tuple[int, int] | None, tuple[date, ...]]] = {}
        is_partial = len(week_dates) < 6
        pref_in_week = bool(pref_days) and any(d.weekday() in pref_days for d in week_dates)

        for state, (base_cost, _, _) in cur_layer.items():
            in_streak, prev_worked_sun = state

            for combo in week_combos[w_idx]:
                combo_set = set(combo)
                streak = in_streak
                excess_days = 0
                gaps = 0
                nonzero_req = 0

                for d in week_dates:
                    if d in combo_set:
                        status = RosterStatus.WEEKLY_OFF
                    else:
                        status = grid[(emp.id, d)]

                    if status == RosterStatus.WORKING:
                        streak += 1
                        if streak > max_consecutive:
                            excess_days += 1
                    else:
                        streak = 0
                        if d in combo_set:
                            gaps += day_drop[d]
                            if day_req[d] > 0:
                                nonzero_req += 1

                # Preference check for this week
                all_week_offs = [
                    d
                    for d in week_dates
                    if d in combo_set or grid[(emp.id, d)] == RosterStatus.WEEKLY_OFF
                ]
                pref_viol = 0
                if pref_in_week and all_week_offs:
                    if not any(d.weekday() in pref_days for d in all_week_offs):
                        pref_viol = 1

                sundays_in_week = [d for d in week_dates if d.weekday() == 6]
                worked_sun = 0
                if sundays_in_week:
                    worked_sun = int(
                        any(
                            d not in combo_set and grid[(emp.id, d)] == RosterStatus.WORKING
                            for d in sundays_in_week
                        )
                    )
                b2b_weekend = 1 if (prev_worked_sun and worked_sun) else 0
                partial_penalty = len(combo) if is_partial else 0

                step_cost = (
                    gaps,
                    excess_days,
                    nonzero_req,
                    pref_viol,
                    b2b_weekend,
                    partial_penalty,
                    worked_sun,
                )
                total_cost = _add_costs(base_cost, step_cost)
                next_state = (streak, worked_sun)

                existing = next_layer.get(next_state)
                if existing is None or total_cost < existing[0]:
                    next_layer[next_state] = (total_cost, state, combo)

        dp_layers.append(next_layer)
        cur_layer = next_layer

    # Reconstruct optimal choice across all weeks
    best_final_state = min(cur_layer.keys(), key=lambda s: cur_layer[s][0])
    chosen_by_week: list[tuple[date, ...]] = [()] * len(weeks)
    cursor_state: tuple[int, int] | None = best_final_state
    for w_idx in range(len(weeks) - 1, -1, -1):
        assert cursor_state is not None
        _, prev_state, combo = dp_layers[w_idx][cursor_state]
        chosen_by_week[w_idx] = combo
        cursor_state = prev_state

    for week_dates, combo in zip(weeks, chosen_by_week):
        for d in combo:
            grid[(emp.id, d)] = RosterStatus.WEEKLY_OFF


def _global_score(
    problem: RosterProblem,
    dates: Sequence[date],
    weeks: Sequence[list[date]],
    active_employees: Sequence[EmployeeData],
    proc_assignees: dict[int, list[int]],
    req_matrix: dict[tuple[int, date], int],
    grid: dict[tuple[int, date], RosterStatus],
) -> tuple[int, int, int]:
    """Compute (total_coverage_gaps, total_streak_excess_days, total_pref_violations)."""
    max_consec = problem.rules.max_consecutive_working_days
    gaps = 0
    for d in dates:
        for proc in problem.processes:
            req = req_matrix.get((proc.id, d), 0)
            if req <= 0:
                continue
            working = sum(
                1
                for eid in proc_assignees.get(proc.id, [])
                if grid.get((eid, d)) == RosterStatus.WORKING
            )
            if working < req:
                gaps += req - working

    excess_days = 0
    pref_violations = 0
    for emp in active_employees:
        streak = problem.prior_working_streak.get(emp.id, 0)
        for d in dates:
            if grid.get((emp.id, d)) == RosterStatus.WORKING:
                streak += 1
                if streak > max_consec:
                    excess_days += 1
            else:
                streak = 0

        pref_days = set(emp.preferred_off_days or ())
        if pref_days:
            for week_dates in weeks:
                offs = [d for d in week_dates if grid.get((emp.id, d)) == RosterStatus.WEEKLY_OFF]
                if offs and any(d.weekday() in pref_days for d in week_dates):
                    if not any(d.weekday() in pref_days for d in offs):
                        pref_violations += 1

    return (gaps, excess_days, pref_violations)


def _auto_grant_holiday_comp_offs(
    problem: RosterProblem,
    dates: Sequence[date],
    active_employees: Sequence[EmployeeData],
    grid: dict[tuple[int, date], RosterStatus],
) -> list[CompOffData]:
    """Ensure employees working an ALL_365 holiday shift have a comp-off entitlement."""
    holiday_dates = holiday_date_set(problem.holidays)
    existing_by_emp: dict[int, list[CompOffData]] = defaultdict(list)
    for co in problem.comp_offs:
        existing_by_emp[co.employee_id].append(co)

    valid_statuses = {"approved", "earned", "available", "pending"}
    consumed_ids: set[int] = set()
    granted: list[CompOffData] = []
    next_id = max((co.id for co in problem.comp_offs), default=0) + 1

    for d in dates:
        if d not in holiday_dates:
            continue
        iso = d.isoformat()
        for emp in active_employees:
            if grid.get((emp.id, d)) != RosterStatus.WORKING:
                continue
            if not employee_has_holiday_work_duty(
                emp.id, d, problem.processes, problem.assignments, holiday_dates
            ):
                continue

            matched = False
            for co in existing_by_emp.get(emp.id, []):
                if co.id not in consumed_ids and co.status in valid_statuses and iso in (co.reason or ""):
                    consumed_ids.add(co.id)
                    matched = True
                    break
            if not matched:
                for co in sorted(existing_by_emp.get(emp.id, []), key=lambda c: c.date):
                    if co.id not in consumed_ids and co.status in valid_statuses and co.date >= d:
                        consumed_ids.add(co.id)
                        matched = True
                        break

            if not matched:
                entitlement_date = d + timedelta(days=1)
                co = CompOffData(
                    id=next_id,
                    employee_id=emp.id,
                    date=entitlement_date,
                    status="earned",
                    reason=f"Earned comp-off for working holiday {iso}",
                )
                next_id += 1
                granted.append(co)
                existing_by_emp[emp.id].append(co)
                consumed_ids.add(co.id)

    return granted


def generate_roster(
    problem: RosterProblem,
    existing_entries: Sequence[RosterEntryData] | None = None,
    preserve_locked: bool = True,
) -> GenerationResult:
    """Deterministically generate (or regenerate) a monthly roster and validate it."""
    dates = month_dates(problem.month)
    active_employees = [e for e in problem.employees if e.active]
    holiday_dates = holiday_date_set(problem.holidays)
    proc_by_id = {p.id: p for p in problem.processes}

    emp_procs: dict[int, list[ProcessData]] = defaultdict(list)
    proc_assignees: dict[int, list[int]] = defaultdict(list)
    active_ids = {e.id for e in active_employees}
    for assign in problem.assignments:
        if assign.employee_id not in active_ids:
            continue
        proc = proc_by_id.get(assign.process_id)
        if proc is None:
            continue
        if proc not in emp_procs[assign.employee_id]:
            emp_procs[assign.employee_id].append(proc)
        if assign.employee_id not in proc_assignees[proc.id]:
            proc_assignees[proc.id].append(assign.employee_id)

    req_matrix = {
        (p.id, d): required_coverage(p, d, holiday_dates)
        for p in problem.processes
        for d in dates
    }

    grid, fixed_cells, locked_map = _build_fixed_grid(
        problem, dates, existing_entries, preserve_locked
    )

    ordered_employees = sorted(
        active_employees,
        key=lambda e: _employee_constraint_priority(e, emp_procs, proc_assignees),
    )
    weeks = _group_weeks(dates)
    max_consec = problem.rules.max_consecutive_working_days

    # Pass 1: exact month-wide DP per employee in most-constrained-first order
    for emp in ordered_employees:
        _optimize_employee_weekly_offs(
            emp,
            weeks,
            emp_procs,
            proc_assignees,
            req_matrix,
            grid,
            fixed_cells,
            max_consec,
            problem.prior_working_streak.get(emp.id, 0),
        )

    # Pass 2: coordinate-descent refinement for employees sharing processes
    shared_emps = [
        emp
        for emp in ordered_employees
        if any(len(proc_assignees.get(p.id, [])) > 1 for p in emp_procs.get(emp.id, []))
    ]
    for _ in range(2):
        improved = False
        for emp in shared_emps:
            before_score = _global_score(
                problem, dates, weeks, ordered_employees, proc_assignees, req_matrix, grid
            )
            snapshot = {d: grid[(emp.id, d)] for d in dates}
            _optimize_employee_weekly_offs(
                emp,
                weeks,
                emp_procs,
                proc_assignees,
                req_matrix,
                grid,
                fixed_cells,
                max_consec,
                problem.prior_working_streak.get(emp.id, 0),
            )
            after_score = _global_score(
                problem, dates, weeks, ordered_employees, proc_assignees, req_matrix, grid
            )
            if after_score < before_score:
                improved = True
            else:
                for d, st in snapshot.items():
                    grid[(emp.id, d)] = st
        if not improved:
            break

    auto_comp_offs = _auto_grant_holiday_comp_offs(
        problem, dates, active_employees, grid
    )

    entries: list[RosterEntryData] = []
    for emp in sorted(active_employees, key=lambda e: e.id):
        for d in dates:
            key = (emp.id, d)
            if key in locked_map:
                entries.append(locked_map[key])
            else:
                entries.append(
                    RosterEntryData(
                        month=problem.month,
                        employee_id=emp.id,
                        date=d,
                        status=grid[key],
                        locked=False,
                        source="auto",
                    )
                )

    augmented_problem = RosterProblem(
        month=problem.month,
        pods=problem.pods,
        employees=problem.employees,
        brands=problem.brands,
        processes=problem.processes,
        assignments=problem.assignments,
        holidays=problem.holidays,
        leaves=problem.leaves,
        comp_offs=list(problem.comp_offs) + auto_comp_offs,
        rules=problem.rules,
        prior_working_streak=problem.prior_working_streak,
    )
    issues = validate(entries, augmented_problem, dates=dates)
    feasible = not any(i.severity == Severity.ERROR for i in issues)

    return GenerationResult(
        entries=entries,
        issues=issues,
        feasible=feasible,
        auto_granted_comp_offs=auto_comp_offs,
    )
