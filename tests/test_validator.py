from datetime import date

from engine.coverage import month_dates
from engine.types import (
    AssignmentData,
    BrandData,
    CalendarType,
    CompOffData,
    EmployeeData,
    HolidayData,
    IssueType,
    LeaveData,
    PodData,
    ProcessData,
    RosterEntryData,
    RosterProblem,
    RosterStatus,
    RuleConfigData,
    Severity,
)
from engine.validator import validate


def _build_week_entries(
    month: str,
    emp_id: int,
    dates: list[date],
    off_dates: set[date] | None = None,
    leave_dates: set[date] | None = None,
    holiday_off_dates: set[date] | None = None,
    comp_off_dates: set[date] | None = None,
) -> list[RosterEntryData]:
    off_dates = off_dates or set()
    leave_dates = leave_dates or set()
    holiday_off_dates = holiday_off_dates or set()
    comp_off_dates = comp_off_dates or set()
    entries = []
    for d in dates:
        if d in leave_dates:
            status = RosterStatus.LEAVE
        elif d in comp_off_dates:
            status = RosterStatus.COMP_OFF
        elif d in holiday_off_dates:
            status = RosterStatus.HOLIDAY_OFF
        elif d in off_dates:
            status = RosterStatus.WEEKLY_OFF
        else:
            status = RosterStatus.WORKING
        entries.append(RosterEntryData(month=month, employee_id=emp_id, date=d, status=status))
    return entries


def test_single_resource_brand_off_on_sunday_is_clean():
    # Week Mon Dec 7 .. Sun Dec 13, 2026
    week = [date(2026, 12, d) for d in range(7, 14)]
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[EmployeeData(1, "Riya", pod_id=1, weekly_off_count=1, preferred_off_days=(6,))],
        brands=[BrandData(1, "Zest")],
        processes=[ProcessData(1, 1, "CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1)],
        assignments=[AssignmentData(1, 1)],
    )
    entries = _build_week_entries("2026-12", 1, week, off_dates={date(2026, 12, 13)})
    issues = validate(entries, problem, dates=week)
    assert issues == []


def test_single_resource_brand_off_on_operating_day_flags_spof_and_no_coverage():
    week = [date(2026, 12, d) for d in range(7, 14)]
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[EmployeeData(1, "Riya", pod_id=1, weekly_off_count=1)],
        brands=[BrandData(1, "Zest")],
        processes=[ProcessData(1, 1, "CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1)],
        assignments=[AssignmentData(1, 1)],
    )
    # Riya takes weekly off on Wednesday Dec 9 instead of Sunday Dec 13
    entries = _build_week_entries("2026-12", 1, week, off_dates={date(2026, 12, 9)})
    issues = validate(entries, problem, dates=week)
    types = {i.type for i in issues}
    assert IssueType.NO_COVERAGE in types
    assert IssueType.SINGLE_POINT_OF_FAILURE in types
    assert any(i.severity == Severity.ERROR for i in issues)


def test_leave_creates_no_coverage_issue_with_plain_english_message():
    week = [date(2026, 12, d) for d in range(7, 14)]
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[EmployeeData(1, "Riya", pod_id=1, weekly_off_count=1)],
        brands=[BrandData(1, "Zest")],
        processes=[ProcessData(1, 1, "CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1)],
        assignments=[AssignmentData(1, 1)],
        leaves=[LeaveData(1, 1, date(2026, 12, 10), date(2026, 12, 10), status="approved", reason="Sick")],
    )
    entries = _build_week_entries(
        "2026-12",
        1,
        week,
        off_dates={date(2026, 12, 13)},
        leave_dates={date(2026, 12, 10)},
    )
    issues = validate(entries, problem, dates=week)
    no_cov = [i for i in issues if i.type == IssueType.NO_COVERAGE]
    assert len(no_cov) == 1
    assert "Zest" in no_cov[0].message
    assert "Riya" in no_cov[0].message
    assert "approved leave" in no_cov[0].message


def test_under_staffed_multi_employee_process():
    week = [date(2026, 12, d) for d in range(7, 14)]
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Gamma", 1)],
        employees=[
            EmployeeData(1, "Priya", pod_id=1, weekly_off_count=1),
            EmployeeData(2, "Deepak", pod_id=1, weekly_off_count=1),
        ],
        brands=[BrandData(1, "VelvetCare")],
        processes=[ProcessData(1, 1, "CS", CalendarType.ALL_365, min_staff_default=2)],
        assignments=[AssignmentData(1, 1), AssignmentData(2, 1)],
    )
    entries = (
        _build_week_entries("2026-12", 1, week, off_dates={date(2026, 12, 8)})
        + _build_week_entries("2026-12", 2, week, off_dates={date(2026, 12, 10)})
    )
    issues = validate(entries, problem, dates=week)
    under = [i for i in issues if i.type == IssueType.UNDER_STAFFED]
    assert len(under) == 2
    assert {i.date for i in under} == {date(2026, 12, 8), date(2026, 12, 10)}


def test_consecutive_days_exceeded_and_weekly_off_missing():
    # 14 days straight without a weekly off
    two_weeks = [date(2026, 12, d) for d in range(7, 21)]
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[EmployeeData(1, "Arjun", pod_id=1, weekly_off_count=1)],
        brands=[BrandData(1, "AuraFit")],
        processes=[ProcessData(1, 1, "CS", CalendarType.ALL_365, min_staff_default=1)],
        assignments=[AssignmentData(1, 1)],
        rules=RuleConfigData(max_consecutive_working_days=6),
    )
    entries = _build_week_entries("2026-12", 1, two_weeks)
    issues = validate(entries, problem, dates=two_weeks)
    types = {i.type for i in issues}
    assert IssueType.CONSECUTIVE_DAYS_EXCEEDED in types
    assert IssueType.WEEKLY_OFF_MISSING in types


def test_overload_flagged_when_exceeding_brand_or_process_limit():
    week = [date(2026, 12, d) for d in range(7, 14)]
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[EmployeeData(1, "Meera", pod_id=1, weekly_off_count=1)],
        brands=[BrandData(1, "B1"), BrandData(2, "B2"), BrandData(3, "B3")],
        processes=[
            ProcessData(1, 1, "CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1),
            ProcessData(2, 2, "CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1),
            ProcessData(3, 3, "CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1),
        ],
        assignments=[AssignmentData(1, 1), AssignmentData(1, 2), AssignmentData(1, 3)],
        rules=RuleConfigData(max_brands_per_day=2, max_processes_per_day=4),
    )
    entries = _build_week_entries("2026-12", 1, week, off_dates={date(2026, 12, 13)})
    issues = validate(entries, problem, dates=week)
    overload = [i for i in issues if i.type == IssueType.OVERLOAD]
    assert len(overload) == 6  # Mon-Sat operating days


def test_preference_violated_is_warning_only():
    week = [date(2026, 12, d) for d in range(7, 14)]
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[
            EmployeeData(1, "Rohan", pod_id=1, weekly_off_count=1, preferred_off_days=(6,)),
            EmployeeData(2, "Backup", pod_id=1, weekly_off_count=1),
        ],
        brands=[BrandData(1, "Kaya")],
        processes=[ProcessData(1, 1, "CS", CalendarType.ALL_EXCEPT_HOLIDAYS, 1)],
        assignments=[AssignmentData(1, 1), AssignmentData(2, 1)],
    )
    # Rohan takes Wednesday off instead of preferred Sunday, Backup covers Wednesday and takes Sunday off
    entries = (
        _build_week_entries("2026-12", 1, week, off_dates={date(2026, 12, 9)})
        + _build_week_entries("2026-12", 2, week, off_dates={date(2026, 12, 13)})
    )
    issues = validate(entries, problem, dates=week)
    assert len(issues) == 1
    assert issues[0].type == IssueType.PREFERENCE_VIOLATED
    assert issues[0].severity == Severity.WARNING


def test_holiday_work_without_compoff_is_flagged():
    week = [date(2026, 12, d) for d in range(21, 28)]  # includes Dec 25 Christmas
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[EmployeeData(1, "Arjun", pod_id=1, weekly_off_count=1)],
        brands=[BrandData(1, "AuraFit")],
        processes=[ProcessData(1, 1, "CS", CalendarType.ALL_365, 1)],
        assignments=[AssignmentData(1, 1)],
        holidays=[HolidayData(date(2026, 12, 25), "Christmas Day")],
        comp_offs=[],  # Missing comp-off entitlement!
    )
    entries = _build_week_entries("2026-12", 1, week, off_dates={date(2026, 12, 27)})
    issues = validate(entries, problem, dates=week)
    comp_issues = [i for i in issues if i.type == IssueType.HOLIDAY_WORK_NO_COMPOFF]
    assert len(comp_issues) == 1

    # With a comp-off entitlement recorded, HOLIDAY_WORK_NO_COMPOFF clears
    problem_with_co = RosterProblem(
        month="2026-12",
        pods=problem.pods,
        employees=problem.employees,
        brands=problem.brands,
        processes=problem.processes,
        assignments=problem.assignments,
        holidays=problem.holidays,
        comp_offs=[
            CompOffData(
                id=1,
                employee_id=1,
                date=date(2026, 12, 29),
                status="earned",
                reason="Worked 2026-12-25",
            )
        ],
    )
    issues2 = validate(entries, problem_with_co, dates=week)
    assert not any(i.type == IssueType.HOLIDAY_WORK_NO_COMPOFF for i in issues2)


def test_working_on_approved_leave_is_flagged():
    days = month_dates("2026-12")[:7]
    problem = RosterProblem(
        month="2026-12",
        pods=[PodData(1, "Alpha", 1)],
        employees=[EmployeeData(1, "Riya", pod_id=1, weekly_off_count=1)],
        brands=[BrandData(1, "Zest")],
        processes=[ProcessData(1, 1, "CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1)],
        assignments=[AssignmentData(1, 1)],
        leaves=[LeaveData(1, 1, date(2026, 12, 3), date(2026, 12, 3), status="approved")],
    )
    # Scheduled WORKING on Dec 3 despite approved leave
    entries = _build_week_entries("2026-12", 1, days, off_dates={date(2026, 12, 6)})
    issues = validate(entries, problem, dates=days)
    assert any(
        i.type == IssueType.LEAVE_VS_COVERAGE and i.date == date(2026, 12, 3)
        for i in issues
    )
