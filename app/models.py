from __future__ import annotations

from datetime import datetime, timezone

from app.extensions import db
from engine.coverage import compute_prior_working_streak, previous_month_str
from engine.types import (
    AssignmentData,
    BrandData,
    CalendarType,
    CompOffData,
    EmployeeData,
    HolidayData,
    LeaveData,
    PodData,
    ProcessData,
    RosterEntryData,
    RosterProblem,
    RosterStatus,
    RuleConfigData,
)


class Pod(db.Model):
    __tablename__ = "pods"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    lead_employee_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "employees.id",
            name="fk_pod_lead_employee",
            use_alter=True,
            ondelete="SET NULL",
        ),
        nullable=True,
    )

    employees = db.relationship(
        "Employee",
        back_populates="pod",
        foreign_keys="Employee.pod_id",
        lazy="select",
    )
    lead_employee = db.relationship(
        "Employee",
        foreign_keys=[lead_employee_id],
        post_update=True,
        lazy="select",
    )

    def to_engine(self) -> PodData:
        return PodData(id=self.id, name=self.name, lead_employee_id=self.lead_employee_id)


class Employee(db.Model):
    __tablename__ = "employees"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    pod_id = db.Column(
        db.Integer,
        db.ForeignKey("pods.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_pod_lead = db.Column(db.Boolean, default=False, nullable=False)
    weekly_off_count = db.Column(db.Integer, default=1, nullable=False)
    preferred_off_days = db.Column(db.JSON, default=list, nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)

    pod = db.relationship(
        "Pod",
        back_populates="employees",
        foreign_keys=[pod_id],
        lazy="select",
    )
    assignments = db.relationship(
        "Assignment",
        back_populates="employee",
        cascade="all, delete-orphan",
        lazy="select",
    )
    leaves = db.relationship(
        "Leave",
        back_populates="employee",
        cascade="all, delete-orphan",
        lazy="select",
    )
    comp_offs = db.relationship(
        "CompOff",
        back_populates="employee",
        cascade="all, delete-orphan",
        lazy="select",
    )
    roster_entries = db.relationship(
        "RosterEntry",
        back_populates="employee",
        cascade="all, delete-orphan",
        lazy="select",
    )

    def to_engine(self) -> EmployeeData:
        prefs = tuple(int(d) for d in (self.preferred_off_days or []))
        return EmployeeData(
            id=self.id,
            name=self.name,
            pod_id=self.pod_id,
            is_pod_lead=bool(self.is_pod_lead),
            weekly_off_count=int(self.weekly_off_count),
            preferred_off_days=prefs,
            active=bool(self.active),
        )


class Brand(db.Model):
    __tablename__ = "brands"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)

    processes = db.relationship(
        "Process",
        back_populates="brand",
        cascade="all, delete-orphan",
        lazy="select",
    )

    def to_engine(self) -> BrandData:
        return BrandData(id=self.id, name=self.name)


class Process(db.Model):
    __tablename__ = "processes"
    __table_args__ = (
        db.UniqueConstraint("brand_id", "name", name="uq_process_brand_name"),
    )

    id = db.Column(db.Integer, primary_key=True)
    brand_id = db.Column(
        db.Integer,
        db.ForeignKey("brands.id", ondelete="CASCADE"),
        nullable=False,
    )
    name = db.Column(db.String(120), nullable=False)
    calendar_type = db.Column(
        db.String(40),
        default=CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS.value,
        nullable=False,
    )
    min_staff_default = db.Column(db.Integer, default=1, nullable=False)
    min_staff_overrides = db.Column(db.JSON, default=dict, nullable=False)

    brand = db.relationship("Brand", back_populates="processes", lazy="select")
    assignments = db.relationship(
        "Assignment",
        back_populates="process",
        cascade="all, delete-orphan",
        lazy="select",
    )

    def to_engine(self) -> ProcessData:
        overrides = {
            str(k): int(v) for k, v in (self.min_staff_overrides or {}).items()
        }
        return ProcessData(
            id=self.id,
            brand_id=self.brand_id,
            name=self.name,
            calendar_type=CalendarType(self.calendar_type),
            min_staff_default=int(self.min_staff_default),
            min_staff_overrides=overrides,
        )


class Assignment(db.Model):
    __tablename__ = "assignments"
    __table_args__ = (
        db.UniqueConstraint("employee_id", "process_id", name="uq_employee_process"),
    )

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(
        db.Integer,
        db.ForeignKey("employees.id", ondelete="CASCADE"),
        nullable=False,
    )
    process_id = db.Column(
        db.Integer,
        db.ForeignKey("processes.id", ondelete="CASCADE"),
        nullable=False,
    )
    allocation_pct = db.Column(db.Float, nullable=True)

    employee = db.relationship("Employee", back_populates="assignments", lazy="select")
    process = db.relationship("Process", back_populates="assignments", lazy="select")

    def to_engine(self) -> AssignmentData:
        return AssignmentData(
            employee_id=self.employee_id,
            process_id=self.process_id,
            allocation_pct=self.allocation_pct,
        )


class Holiday(db.Model):
    __tablename__ = "holidays"
    __table_args__ = (
        db.UniqueConstraint("date", "scope", name="uq_holiday_date_scope"),
    )

    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, nullable=False, index=True)
    name = db.Column(db.String(150), nullable=False)
    scope = db.Column(db.String(50), default="company-wide", nullable=False)

    def to_engine(self) -> HolidayData:
        return HolidayData(date=self.date, name=self.name, scope=self.scope)


class Leave(db.Model):
    __tablename__ = "leaves"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(
        db.Integer,
        db.ForeignKey("employees.id", ondelete="CASCADE"),
        nullable=False,
    )
    start_date = db.Column(db.Date, nullable=False, index=True)
    end_date = db.Column(db.Date, nullable=False, index=True)
    status = db.Column(db.String(20), default="pending", nullable=False)
    reason = db.Column(db.String(255), default="", nullable=False)

    employee = db.relationship("Employee", back_populates="leaves", lazy="select")

    def to_engine(self) -> LeaveData:
        return LeaveData(
            id=self.id,
            employee_id=self.employee_id,
            start_date=self.start_date,
            end_date=self.end_date,
            status=self.status,
            reason=self.reason,
        )


class CompOff(db.Model):
    __tablename__ = "comp_offs"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(
        db.Integer,
        db.ForeignKey("employees.id", ondelete="CASCADE"),
        nullable=False,
    )
    date = db.Column(db.Date, nullable=False, index=True)
    status = db.Column(db.String(20), default="approved", nullable=False)
    reason = db.Column(db.String(255), default="", nullable=False)

    employee = db.relationship("Employee", back_populates="comp_offs", lazy="select")

    def to_engine(self) -> CompOffData:
        return CompOffData(
            id=self.id,
            employee_id=self.employee_id,
            date=self.date,
            status=self.status,
            reason=self.reason,
        )


class RosterEntry(db.Model):
    __tablename__ = "roster_entries"
    __table_args__ = (
        db.UniqueConstraint("month", "employee_id", "date", name="uq_roster_month_emp_date"),
    )

    id = db.Column(db.Integer, primary_key=True)
    month = db.Column(db.String(7), nullable=False, index=True)
    employee_id = db.Column(
        db.Integer,
        db.ForeignKey("employees.id", ondelete="CASCADE"),
        nullable=False,
    )
    date = db.Column(db.Date, nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False)
    locked = db.Column(db.Boolean, default=False, nullable=False)
    source = db.Column(db.String(20), default="auto", nullable=False)

    employee = db.relationship("Employee", back_populates="roster_entries", lazy="select")

    def to_engine(self) -> RosterEntryData:
        return RosterEntryData(
            month=self.month,
            employee_id=self.employee_id,
            date=self.date,
            status=RosterStatus(self.status),
            locked=bool(self.locked),
            source=self.source,
        )


class RosterVersion(db.Model):
    __tablename__ = "roster_versions"

    id = db.Column(db.Integer, primary_key=True)
    month = db.Column(db.String(7), nullable=False, index=True)
    status = db.Column(db.String(20), default="draft", nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class RuleConfig(db.Model):
    __tablename__ = "rule_configs"

    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(80), unique=True, nullable=False)
    value = db.Column(db.Integer, nullable=False)
    description = db.Column(db.String(255), default="", nullable=False)


class ChangeLog(db.Model):
    __tablename__ = "change_logs"

    id = db.Column(db.Integer, primary_key=True)
    month = db.Column(db.String(7), nullable=False, index=True)
    action = db.Column(db.String(60), nullable=False)
    details = db.Column(db.Text, nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


def load_rules_from_db() -> RuleConfigData:
    rows = {r.key: r.value for r in RuleConfig.query.all()}
    return RuleConfigData(
        max_consecutive_working_days=rows.get("max_consecutive_working_days", 6),
        max_processes_per_day=rows.get("max_processes_per_day", 4),
        max_brands_per_day=rows.get("max_brands_per_day", 2),
        default_weekly_off_count=rows.get("default_weekly_off_count", 1),
    )


def load_problem_from_db(month: str) -> RosterProblem:
    prev_month = previous_month_str(month)
    prev_entries = [
        r.to_engine()
        for r in RosterEntry.query.filter_by(month=prev_month).all()
    ]
    prior_streak = compute_prior_working_streak(prev_entries, prev_month)

    return RosterProblem(
        month=month,
        pods=[p.to_engine() for p in Pod.query.order_by(Pod.id).all()],
        employees=[e.to_engine() for e in Employee.query.order_by(Employee.id).all()],
        brands=[b.to_engine() for b in Brand.query.order_by(Brand.id).all()],
        processes=[pr.to_engine() for pr in Process.query.order_by(Process.id).all()],
        assignments=[a.to_engine() for a in Assignment.query.order_by(Assignment.id).all()],
        holidays=[h.to_engine() for h in Holiday.query.order_by(Holiday.date).all()],
        leaves=[lv.to_engine() for lv in Leave.query.order_by(Leave.id).all()],
        comp_offs=[co.to_engine() for co in CompOff.query.order_by(CompOff.id).all()],
        rules=load_rules_from_db(),
        prior_working_streak=prior_streak,
    )
