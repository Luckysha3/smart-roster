from datetime import date

from engine.coverage import (
    compute_coverage_matrix,
    employee_has_holiday_work_duty,
    is_process_operating,
    month_dates,
    required_coverage,
)
from engine.types import (
    AssignmentData,
    CalendarType,
    HolidayData,
    ProcessData,
)


def test_required_coverage_all_365_includes_sundays_and_holidays():
    holidays = [HolidayData(date=date(2026, 12, 25), name="Christmas")]
    proc = ProcessData(
        id=1,
        brand_id=1,
        name="CS",
        calendar_type=CalendarType.ALL_365,
        min_staff_default=2,
        min_staff_overrides={"6": 1, "2026-12-25": 3},
    )

    # Regular weekday (Tue Dec 1)
    assert required_coverage(proc, date(2026, 12, 1), holidays) == 2
    # Sunday (Dec 6) -> weekday override "6" -> 1
    assert required_coverage(proc, date(2026, 12, 6), holidays) == 1
    # Holiday (Fri Dec 25) -> date override -> 3
    assert required_coverage(proc, date(2026, 12, 25), holidays) == 3


def test_required_coverage_all_except_holidays():
    holidays = [HolidayData(date=date(2026, 12, 25), name="Christmas")]
    proc = ProcessData(
        id=2,
        brand_id=1,
        name="CS",
        calendar_type=CalendarType.ALL_EXCEPT_HOLIDAYS,
        min_staff_default=1,
    )

    # Operates on Sunday
    assert is_process_operating(proc, date(2026, 12, 6), holidays) is True
    assert required_coverage(proc, date(2026, 12, 6), holidays) == 1
    # Closed on public holiday
    assert is_process_operating(proc, date(2026, 12, 25), holidays) is False
    assert required_coverage(proc, date(2026, 12, 25), holidays) == 0


def test_required_coverage_except_sundays_and_holidays():
    holidays = [
        HolidayData(date=date(2026, 12, 18), name="Winter Holiday"),
        HolidayData(date=date(2026, 12, 25), name="Christmas"),
    ]
    proc = ProcessData(
        id=3,
        brand_id=1,
        name="ACC",
        calendar_type=CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS,
        min_staff_default=2,
        min_staff_overrides={"mon": 3},
    )

    # Monday Dec 7 -> weekday name override -> 3
    assert required_coverage(proc, date(2026, 12, 7), holidays) == 3
    # Sunday Dec 6 -> closed -> 0
    assert required_coverage(proc, date(2026, 12, 6), holidays) == 0
    # Holiday Fri Dec 18 -> closed -> 0
    assert required_coverage(proc, date(2026, 12, 18), holidays) == 0


def test_non_company_wide_holiday_does_not_close_company_process():
    holidays = [HolidayData(date=date(2026, 12, 21), name="Local", scope="regional")]
    proc = ProcessData(
        id=4,
        brand_id=1,
        name="CS",
        calendar_type=CalendarType.ALL_EXCEPT_HOLIDAYS,
        min_staff_default=1,
    )
    assert required_coverage(proc, date(2026, 12, 21), holidays) == 1


def test_month_dates_and_matrix():
    days = month_dates("2026-12")
    assert len(days) == 31
    assert days[0] == date(2026, 12, 1)
    assert days[-1] == date(2026, 12, 31)

    proc = ProcessData(
        id=1,
        brand_id=1,
        name="CS",
        calendar_type=CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS,
        min_staff_default=1,
    )
    matrix = compute_coverage_matrix([proc], days, [date(2026, 12, 25)])
    assert matrix[(1, date(2026, 12, 25))] == 0
    assert matrix[(1, date(2026, 12, 6))] == 0
    assert matrix[(1, date(2026, 12, 7))] == 1


def test_employee_holiday_work_duty():
    holidays = [HolidayData(date=date(2026, 12, 25), name="Christmas")]
    p_365 = ProcessData(1, 1, "CS", CalendarType.ALL_365, 1)
    p_hol = ProcessData(2, 2, "ACC", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1)
    assignments = [
        AssignmentData(employee_id=1, process_id=1),
        AssignmentData(employee_id=2, process_id=2),
    ]

    assert employee_has_holiday_work_duty(1, date(2026, 12, 25), [p_365, p_hol], assignments, holidays) is True
    assert employee_has_holiday_work_duty(2, date(2026, 12, 25), [p_365, p_hol], assignments, holidays) is False
