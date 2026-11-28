from datetime import date

from engine.backups import apply_backup_simulation, suggest_backups
from engine.coverage import month_dates
from engine.generator import generate_roster
from engine.types import (
    AssignmentData,
    BrandData,
    CalendarType,
    EmployeeData,
    HolidayData,
    IssueType,
    LeaveData,
    PodData,
    ProcessData,
    RosterEntryData,
    RosterProblem,
    RosterStatus,
    Severity,
)
from engine.validator import validate


def test_mandatory_coverage_beats_preference():
    # Single employee assigned to ALL_EXCEPT_HOLIDAYS, prefers Sunday off.
    # Since process operates on Sunday, generator MUST NOT give Sunday off.
    # Instead, employee gets another day (Wait: if sole employee on ALL_EXCEPT_HOLIDAYS,
    # any off day drops coverage! Let's test 2 employees sharing an ALL_EXCEPT_HOLIDAYS process
    # where Employee 1 prefers Sunday, OR 1 employee on EXCEPT_SUNDAYS vs ALL_EXCEPT_HOLIDAYS).
    # Better: 2 employees on ALL_EXCEPT_HOLIDAYS where BOTH prefer Sunday off.
    # At least one MUST work Sunday (mandatory coverage beats preference -> PREFERENCE_VIOLATED warning, 0 ERRORs).
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[
            EmployeeData(1, "Rohan", pod_id=1, weekly_off_count=1, preferred_off_days=(6,)),
            EmployeeData(2, "Backup", pod_id=1, weekly_off_count=1, preferred_off_days=(6,)),
        ],
        brands=[BrandData(1, "Kaya")],
        processes=[ProcessData(1, 1, "CS", CalendarType.ALL_EXCEPT_HOLIDAYS, min_staff_default=1)],
        assignments=[AssignmentData(1, 1), AssignmentData(2, 1)],
        holidays=[HolidayData(date(2026, 12, 25), "Christmas")],
    )
    result = generate_roster(problem)
    assert result.feasible is True
    assert not any(i.severity == Severity.ERROR for i in result.issues)
    assert any(i.type == IssueType.PREFERENCE_VIOLATED and i.severity == Severity.WARNING for i in result.issues)


def test_generator_never_marks_infeasible_roster_as_valid():
    # Sole employee on ALL_365 process -> impossible to give weekly offs without coverage gaps
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Delta", 1)],
        employees=[EmployeeData(1, "Vikram", pod_id=1, weekly_off_count=1, preferred_off_days=(6,))],
        brands=[BrandData(1, "Aarav Nutrition")],
        processes=[ProcessData(1, 1, "CS", CalendarType.ALL_365, min_staff_default=1)],
        assignments=[AssignmentData(1, 1)],
    )
    result = generate_roster(problem)
    assert result.feasible is False
    assert any(i.severity == Severity.ERROR for i in result.issues)
    assert any(i.type == IssueType.NO_COVERAGE for i in result.issues)


def test_single_resource_except_sundays_lands_on_sundays_cleanly():
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[EmployeeData(1, "Riya", pod_id=1, weekly_off_count=1, preferred_off_days=(2,))],
        brands=[BrandData(1, "Zest")],
        processes=[ProcessData(1, 1, "CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, min_staff_default=1)],
        assignments=[AssignmentData(1, 1)],
        holidays=[HolidayData(date(2026, 12, 25), "Christmas")],
    )
    # Note Riya prefers Wednesday (2), but Zest operates Mon-Sat! Mandatory coverage forces Sunday (6) off.
    result = generate_roster(problem)
    assert result.feasible is True
    assert not any(i.severity == Severity.ERROR for i in result.issues)
    offs = [e for e in result.entries if e.status == RosterStatus.WEEKLY_OFF]
    assert all(e.date.weekday() == 6 for e in offs)


def test_regeneration_respects_locked_cells():
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[
            EmployeeData(1, "Alice", pod_id=1, weekly_off_count=1),
            EmployeeData(2, "Bob", pod_id=1, weekly_off_count=1),
        ],
        brands=[BrandData(1, "AuraFit")],
        processes=[ProcessData(1, 1, "CS", CalendarType.ALL_365, min_staff_default=1)],
        assignments=[AssignmentData(1, 1), AssignmentData(2, 1)],
    )
    initial = generate_roster(problem)
    assert initial.feasible is True

    # Lock Alice as WEEKLY_OFF on Dec 10 and Bob as WORKING on Dec 10
    locked_entries = []
    for e in initial.entries:
        if e.employee_id == 1 and e.date == date(2026, 12, 10):
            locked_entries.append(
                RosterEntryData("2026-12", 1, date(2026, 12, 10), RosterStatus.WEEKLY_OFF, locked=True, source="manual")
            )
        elif e.employee_id == 2 and e.date == date(2026, 12, 10):
            locked_entries.append(
                RosterEntryData("2026-12", 2, date(2026, 12, 10), RosterStatus.WORKING, locked=True, source="manual")
            )
        else:
            locked_entries.append(e)

    regen = generate_roster(problem, existing_entries=locked_entries, preserve_locked=True)
    entry_map = {(e.employee_id, e.date): e for e in regen.entries}
    assert entry_map[(1, date(2026, 12, 10))].status == RosterStatus.WEEKLY_OFF
    assert entry_map[(1, date(2026, 12, 10))].locked is True
    assert entry_map[(2, date(2026, 12, 10))].status == RosterStatus.WORKING
    assert entry_map[(2, date(2026, 12, 10))].locked is True


def test_backup_suggestions_clear_single_resource_leave_gap():
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 2), PodData(2, "Beta", 3)],
        employees=[
            EmployeeData(1, "Riya", pod_id=1, weekly_off_count=1),
            EmployeeData(2, "Pooja", pod_id=1, weekly_off_count=1),  # Same pod floater
            EmployeeData(3, "Manish", pod_id=2, weekly_off_count=1),  # Other pod floater
        ],
        brands=[BrandData(1, "Zest")],
        processes=[ProcessData(1, 1, "CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, min_staff_default=1)],
        assignments=[AssignmentData(1, 1)],
        leaves=[LeaveData(1, 1, date(2026, 12, 14), date(2026, 12, 14), status="approved", reason="Leave")],
    )
    gen = generate_roster(problem)
    assert gen.feasible is False
    assert any(i.type == IssueType.NO_COVERAGE and i.date == date(2026, 12, 14) for i in gen.issues)

    candidates = suggest_backups(gen.entries, problem, date(2026, 12, 14), process_id=1)
    assert len(candidates) >= 2
    # Same pod free candidate ranked first
    top = candidates[0]
    assert top.employee_name == "Pooja"
    assert top.same_pod is True
    assert top.errors_after == 0
    assert top.creates_new_gap is False

    sim_entries, sim_problem = apply_backup_simulation(
        gen.entries, problem, top.employee_id, 1, date(2026, 12, 14)
    )
    post_issues = validate(sim_entries, sim_problem, dates=month_dates("2026-12"))
    assert not any(i.severity == Severity.ERROR for i in post_issues)


def test_streak_across_week_boundary():
    # Employee 1 has a locked WEEKLY_OFF on Mon Dec 7 (day 1 of week 2).
    # Without lookback, placing week 3's off on Tue Dec 15..Sun Dec 20 creates >6 consecutive working days.
    # Generator MUST place week 3's off no later than Mon Dec 14 (day 7 of streak).
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[
            EmployeeData(1, "Arjun", pod_id=1, weekly_off_count=1, preferred_off_days=(6,)),
            EmployeeData(2, "Nikhil", pod_id=1, weekly_off_count=1, preferred_off_days=(6,)),
        ],
        brands=[BrandData(1, "AuraFit")],
        processes=[ProcessData(1, 1, "CS", CalendarType.ALL_365, min_staff_default=1)],
        assignments=[AssignmentData(1, 1), AssignmentData(2, 1)],
    )
    locked = [
        RosterEntryData(
            month="2026-12",
            employee_id=1,
            date=date(2026, 12, 7),
            status=RosterStatus.WEEKLY_OFF,
            locked=True,
            source="manual",
        )
    ]
    result = generate_roster(problem, existing_entries=locked, preserve_locked=True)
    assert result.feasible is True
    assert not any(i.type == IssueType.CONSECUTIVE_DAYS_EXCEEDED for i in result.issues)
    emap = {(e.employee_id, e.date): e.status for e in result.entries}
    # Between Dec 8 and Dec 14, Arjun must have at least one non-WORKING day by Dec 14
    assert any(
        emap[(1, date(2026, 12, d))] != RosterStatus.WORKING for d in range(8, 15)
    )


def test_streak_across_month_boundary():
    # Employee worked last 5 days of November (Nov 26..30).
    # In Dec 2026, Dec 1 (streak=6) and Dec 2 (streak=7) cannot both be WORKING.
    from engine.coverage import compute_prior_working_streak

    nov_dates = month_dates("2026-11")
    nov_entries = [
        RosterEntryData(
            month="2026-11",
            employee_id=1,
            date=d,
            status=RosterStatus.WEEKLY_OFF if d == date(2026, 11, 25) else RosterStatus.WORKING,
        )
        for d in nov_dates
    ]
    prior = compute_prior_working_streak(nov_entries, "2026-11")
    assert prior == {1: 5}

    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[
            EmployeeData(1, "Alice", pod_id=1, weekly_off_count=1, preferred_off_days=(6,)),
            EmployeeData(2, "Bob", pod_id=1, weekly_off_count=1, preferred_off_days=(6,)),
        ],
        brands=[BrandData(1, "AuraFit")],
        processes=[ProcessData(1, 1, "CS", CalendarType.ALL_365, min_staff_default=1)],
        assignments=[AssignmentData(1, 1), AssignmentData(2, 1)],
        prior_working_streak=prior,
    )
    result = generate_roster(problem)
    assert result.feasible is True
    assert not any(i.type == IssueType.CONSECUTIVE_DAYS_EXCEEDED for i in result.issues)
    emap = {(e.employee_id, e.date): e.status for e in result.entries}
    # Must take off on Dec 1 or Dec 2 to keep cross-month streak <= 6
    assert (
        emap[(1, date(2026, 12, 1))] != RosterStatus.WORKING
        or emap[(1, date(2026, 12, 2))] != RosterStatus.WORKING
    )


def test_unavoidable_consecutive_days_flagged_with_reason():
    # Employee 1 is sole owner of ALL_365 and has 7 consecutive locked WORKING days (Dec 7..13).
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[EmployeeData(1, "Solo", pod_id=1, weekly_off_count=1)],
        brands=[BrandData(1, "Omni")],
        processes=[ProcessData(1, 1, "CS", CalendarType.ALL_365, min_staff_default=1)],
        assignments=[AssignmentData(1, 1)],
    )
    locked = [
        RosterEntryData(
            month="2026-12",
            employee_id=1,
            date=date(2026, 12, d),
            status=RosterStatus.WORKING,
            locked=True,
            source="manual",
        )
        for d in range(7, 14)
    ]
    result = generate_roster(problem, existing_entries=locked, preserve_locked=True)
    assert result.feasible is False
    consec = [i for i in result.issues if i.type == IssueType.CONSECUTIVE_DAYS_EXCEEDED]
    assert len(consec) >= 1
    assert "unavoidable" in consec[0].message.lower()

