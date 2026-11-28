from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum


class CalendarType(str, Enum):
    ALL_365 = "ALL_365"
    ALL_EXCEPT_HOLIDAYS = "ALL_EXCEPT_HOLIDAYS"
    EXCEPT_SUNDAYS_AND_HOLIDAYS = "EXCEPT_SUNDAYS_AND_HOLIDAYS"


class RosterStatus(str, Enum):
    WORKING = "WORKING"
    WEEKLY_OFF = "WEEKLY_OFF"
    HOLIDAY_OFF = "HOLIDAY_OFF"
    LEAVE = "LEAVE"
    COMP_OFF = "COMP_OFF"


class Severity(str, Enum):
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


class IssueType(str, Enum):
    NO_COVERAGE = "NO_COVERAGE"
    UNDER_STAFFED = "UNDER_STAFFED"
    LEAVE_VS_COVERAGE = "LEAVE_VS_COVERAGE"
    SINGLE_POINT_OF_FAILURE = "SINGLE_POINT_OF_FAILURE"
    OVERLOAD = "OVERLOAD"
    CONSECUTIVE_DAYS_EXCEEDED = "CONSECUTIVE_DAYS_EXCEEDED"
    WEEKLY_OFF_MISSING = "WEEKLY_OFF_MISSING"
    WEEKLY_OFF_EXCESS = "WEEKLY_OFF_EXCESS"
    PREFERENCE_VIOLATED = "PREFERENCE_VIOLATED"
    HOLIDAY_WORK_NO_COMPOFF = "HOLIDAY_WORK_NO_COMPOFF"


@dataclass(frozen=True)
class PodData:
    id: int
    name: str
    lead_employee_id: int | None = None


@dataclass(frozen=True)
class EmployeeData:
    id: int
    name: str
    pod_id: int | None = None
    is_pod_lead: bool = False
    weekly_off_count: int = 1
    preferred_off_days: tuple[int, ...] = ()
    active: bool = True


@dataclass(frozen=True)
class BrandData:
    id: int
    name: str


@dataclass(frozen=True)
class ProcessData:
    id: int
    brand_id: int
    name: str
    calendar_type: CalendarType
    min_staff_default: int = 1
    min_staff_overrides: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class AssignmentData:
    employee_id: int
    process_id: int
    allocation_pct: float | None = None


@dataclass(frozen=True)
class HolidayData:
    date: date
    name: str
    scope: str = "company-wide"


@dataclass(frozen=True)
class LeaveData:
    id: int
    employee_id: int
    start_date: date
    end_date: date
    status: str = "approved"
    reason: str = ""


@dataclass(frozen=True)
class CompOffData:
    id: int
    employee_id: int
    date: date
    status: str = "approved"
    reason: str = ""


@dataclass(frozen=True)
class RosterEntryData:
    month: str
    employee_id: int
    date: date
    status: RosterStatus
    locked: bool = False
    source: str = "auto"


@dataclass(frozen=True)
class RuleConfigData:
    max_consecutive_working_days: int = 6
    max_processes_per_day: int = 4
    max_brands_per_day: int = 2
    default_weekly_off_count: int = 1


@dataclass(frozen=True)
class RosterProblem:
    month: str
    pods: list[PodData] = field(default_factory=list)
    employees: list[EmployeeData] = field(default_factory=list)
    brands: list[BrandData] = field(default_factory=list)
    processes: list[ProcessData] = field(default_factory=list)
    assignments: list[AssignmentData] = field(default_factory=list)
    holidays: list[HolidayData] = field(default_factory=list)
    leaves: list[LeaveData] = field(default_factory=list)
    comp_offs: list[CompOffData] = field(default_factory=list)
    rules: RuleConfigData = field(default_factory=RuleConfigData)
    prior_working_streak: dict[int, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Issue:
    severity: Severity
    type: IssueType
    brand: str | None
    process: str | None
    employee: str | None
    date: date | None
    message: str
    suggested_fix: str
    brand_id: int | None = None
    process_id: int | None = None
    employee_id: int | None = None

    def to_dict(self) -> dict:
        return {
            "severity": self.severity.value,
            "type": self.type.value,
            "brand": self.brand,
            "process": self.process,
            "employee": self.employee,
            "date": self.date.isoformat() if self.date else None,
            "message": self.message,
            "suggested_fix": self.suggested_fix,
            "brand_id": self.brand_id,
            "process_id": self.process_id,
            "employee_id": self.employee_id,
        }
