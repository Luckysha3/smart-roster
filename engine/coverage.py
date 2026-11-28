from __future__ import annotations

import calendar
from collections.abc import Iterable, Sequence
from datetime import date

from engine.types import (
    AssignmentData,
    CalendarType,
    HolidayData,
    ProcessData,
    RosterEntryData,
    RosterStatus,
)

_WEEKDAY_MAP: dict[str, int] = {
    "0": 0,
    "mon": 0,
    "monday": 0,
    "1": 1,
    "tue": 1,
    "tuesday": 1,
    "2": 2,
    "wed": 2,
    "wednesday": 2,
    "3": 3,
    "thu": 3,
    "thursday": 3,
    "4": 4,
    "fri": 4,
    "friday": 4,
    "5": 5,
    "sat": 5,
    "saturday": 5,
    "6": 6,
    "sun": 6,
    "sunday": 6,
}


def month_dates(month: str) -> list[date]:
    """Return every calendar date in a YYYY-MM month string, in ascending order."""
    parts = month.strip().split("-")
    if len(parts) != 2:
        raise ValueError(f"Invalid month format '{month}'; expected YYYY-MM.")
    year, mon = int(parts[0]), int(parts[1])
    if not 1 <= mon <= 12:
        raise ValueError(f"Invalid month number in '{month}'.")
    _, num_days = calendar.monthrange(year, mon)
    return [date(year, mon, day) for day in range(1, num_days + 1)]


def previous_month_str(month: str) -> str:
    """Return the YYYY-MM string immediately preceding `month`."""
    parts = month.strip().split("-")
    year, mon = int(parts[0]), int(parts[1])
    if mon == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{mon - 1:02d}"


def compute_prior_working_streak(
    prev_entries: Sequence[RosterEntryData],
    prev_month: str,
) -> dict[int, int]:
    """Compute trailing consecutive WORKING days at the end of `prev_month` per employee."""
    if not prev_entries:
        return {}
    prev_dates = month_dates(prev_month)
    entry_map = {(e.employee_id, e.date): e.status for e in prev_entries}
    emp_ids = {e.employee_id for e in prev_entries}

    streaks: dict[int, int] = {}
    for eid in emp_ids:
        streak = 0
        for d in reversed(prev_dates):
            if entry_map.get((eid, d)) == RosterStatus.WORKING:
                streak += 1
            else:
                break
        if streak > 0:
            streaks[eid] = streak
    return streaks


def holiday_date_set(holidays: Iterable[HolidayData | date]) -> set[date]:
    """Normalize a collection of HolidayData or date objects into company-wide holiday dates."""
    dates: set[date] = set()
    for item in holidays:
        if isinstance(item, HolidayData):
            if item.scope == "company-wide":
                dates.add(item.date)
        else:
            dates.add(item)
    return dates


def is_process_operating(
    process: ProcessData,
    target_date: date,
    holidays: Iterable[HolidayData | date],
) -> bool:
    """Determine whether a process operates on target_date based on its calendar_type."""
    holiday_dates = holiday_date_set(holidays)
    cal = CalendarType(process.calendar_type)

    if cal == CalendarType.ALL_365:
        return True
    if cal == CalendarType.ALL_EXCEPT_HOLIDAYS:
        return target_date not in holiday_dates
    if cal == CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS:
        return target_date.weekday() != 6 and target_date not in holiday_dates
    raise ValueError(f"Unsupported calendar_type: {process.calendar_type}")


def _resolve_override(
    overrides: dict[str, int] | None,
    target_date: date,
) -> int | None:
    if not overrides:
        return None

    iso_key = target_date.isoformat()
    if iso_key in overrides:
        return int(overrides[iso_key])

    weekday = target_date.weekday()
    for raw_key, raw_val in overrides.items():
        normalized = str(raw_key).strip().lower()
        if _WEEKDAY_MAP.get(normalized) == weekday:
            return int(raw_val)
    return None


def required_coverage(
    process: ProcessData,
    target_date: date,
    holidays: Iterable[HolidayData | date],
) -> int:
    """Return required minimum staff for (process, target_date).

    Separates operating calendar from staff schedules: returns 0 on closed days,
    otherwise applies date override -> weekday override -> min_staff_default.
    """
    if not is_process_operating(process, target_date, holidays):
        return 0

    override = _resolve_override(process.min_staff_overrides, target_date)
    count = override if override is not None else process.min_staff_default
    return max(0, int(count))


def compute_coverage_matrix(
    processes: Sequence[ProcessData],
    dates: Sequence[date],
    holidays: Iterable[HolidayData | date],
) -> dict[tuple[int, date], int]:
    """Compute required coverage for every (process_id, date) pair."""
    holiday_dates = holiday_date_set(holidays)
    return {
        (proc.id, day): required_coverage(proc, day, holiday_dates)
        for proc in processes
        for day in dates
    }


def employee_operating_processes(
    employee_id: int,
    target_date: date,
    processes: Sequence[ProcessData],
    assignments: Sequence[AssignmentData],
    holidays: Iterable[HolidayData | date],
) -> list[ProcessData]:
    """Return assigned processes for an employee that require coverage on target_date."""
    holiday_dates = holiday_date_set(holidays)
    assigned_proc_ids = {
        a.process_id for a in assignments if a.employee_id == employee_id
    }
    return [
        proc
        for proc in processes
        if proc.id in assigned_proc_ids
        and required_coverage(proc, target_date, holiday_dates) > 0
    ]


def employee_has_holiday_work_duty(
    employee_id: int,
    target_date: date,
    processes: Sequence[ProcessData],
    assignments: Sequence[AssignmentData],
    holidays: Iterable[HolidayData | date],
) -> bool:
    """Return True if target_date is a holiday and employee covers an active ALL_365 process."""
    holiday_dates = holiday_date_set(holidays)
    if target_date not in holiday_dates:
        return False
    operating = employee_operating_processes(
        employee_id, target_date, processes, assignments, holiday_dates
    )
    return any(CalendarType(p.calendar_type) == CalendarType.ALL_365 for p in operating)
