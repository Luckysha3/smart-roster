from __future__ import annotations

import argparse
from datetime import date

from app.extensions import db
from app.models import (
    Assignment,
    Brand,
    CompOff,
    Employee,
    Holiday,
    Leave,
    Pod,
    Process,
    RosterEntry,
    RosterVersion,
    RuleConfig,
)
from engine.types import CalendarType


def seed_database(reset: bool = False) -> dict[str, int]:
    """Populate the database with realistic CX operations seed data."""
    if reset:
        RosterEntry.query.delete()
        RosterVersion.query.delete()
        Assignment.query.delete()
        Leave.query.delete()
        CompOff.query.delete()
        Holiday.query.delete()
        Process.query.delete()
        Brand.query.delete()
        for pod in Pod.query.all():
            pod.lead_employee_id = None
        db.session.flush()
        Employee.query.delete()
        Pod.query.delete()
        RuleConfig.query.delete()
        db.session.commit()

    if Pod.query.first() is not None:
        return {
            "pods": Pod.query.count(),
            "employees": Employee.query.count(),
            "brands": Brand.query.count(),
            "processes": Process.query.count(),
            "assignments": Assignment.query.count(),
        }

    # 1. Configurable scheduling rules
    rules = [
        RuleConfig(
            key="max_consecutive_working_days",
            value=6,
            description="Maximum consecutive WORKING days allowed before a weekly off.",
        ),
        RuleConfig(
            key="max_processes_per_day",
            value=4,
            description="Maximum active processes an employee can cover in one day.",
        ),
        RuleConfig(
            key="max_brands_per_day",
            value=2,
            description="Maximum distinct brands an employee can cover in one day.",
        ),
        RuleConfig(
            key="default_weekly_off_count",
            value=1,
            description="Default weekly offs granted per employee per week.",
        ),
    ]
    db.session.add_all(rules)

    # 2. 5 Pods & 35 Employees (7 per pod, 1 lead each)
    pod_specs = [
        (
            "Pod Alpha",
            [
                ("Arjun Nair", True, 1, [2]),
                ("Riya Sharma", False, 1, [6]),
                ("Rohan Mehta", False, 1, [6]),  # Prefers Sun, but Kaya CS is ALL_EXCEPT_HOLIDAYS
                ("Sneha Patel", False, 1, [6]),
                ("Aakash Gupta", False, 1, [5]),
                ("Pooja Deshpande", False, 1, [6]),
                ("Vivek Saxena", False, 1, []),
            ],
        ),
        (
            "Pod Beta",
            [
                ("Kavita Nambiar", True, 1, [6]),
                ("Devika Rao", False, 1, [6]),
                ("Siddharth Verma", False, 1, [1]),
                ("Nikhil Kapoor", False, 1, [3]),
                ("Kabir Malhotra", False, 1, [6]),
                ("Shreya Kulkarni", False, 1, [5]),
                ("Manish Tiwari", False, 1, []),
            ],
        ),
        (
            "Pod Gamma",
            [
                ("Karthik Subramanian", True, 1, [6]),
                ("Ananya Joshi", False, 1, [6]),
                ("Meera Krishnan", False, 1, [6]),
                ("Priya Iyer", False, 1, [4]),
                ("Gaurav Bansal", False, 1, [6]),
                ("Nisha Agarwal", False, 1, [2]),
                ("Pranav Hegde", False, 1, []),
            ],
        ),
        (
            "Pod Delta",
            [
                ("Neha Choudhary", True, 1, [6]),
                ("Harshvardhan Singh", False, 1, [6]),
                ("Vikram Deshmukh", False, 1, [6]),  # Sole owner of ALL_365 Aarav Nutrition
                ("Deepak Menon", False, 1, [0]),
                ("Ishita Bose", False, 1, [5]),
                ("Rajat Bhatia", False, 1, [6]),
                ("Swati Mishra", False, 1, []),
            ],
        ),
        (
            "Pod Echo",
            [
                ("Varun Sethi", True, 1, [6]),
                ("Tanvi Kulkarni", False, 1, [6]),
                ("Zoya Khan", False, 1, [6]),
                ("Aditi Chatterjee", False, 1, [6]),
                ("Kunal Oberoi", False, 1, [3]),
                ("Diya Sengupta", False, 1, [5]),
                ("Omkar Patil", False, 1, []),
            ],
        ),
    ]

    emp_by_name: dict[str, Employee] = {}
    for pod_name, members in pod_specs:
        pod = Pod(name=pod_name)
        db.session.add(pod)
        db.session.flush()
        lead_emp = None
        for emp_name, is_lead, off_count, prefs in members:
            emp = Employee(
                name=emp_name,
                pod_id=pod.id,
                is_pod_lead=is_lead,
                weekly_off_count=off_count,
                preferred_off_days=prefs,
                active=True,
            )
            db.session.add(emp)
            db.session.flush()
            emp_by_name[emp_name] = emp
            if is_lead:
                lead_emp = emp
        if lead_emp is not None:
            pod.lead_employee_id = lead_emp.id

    # 3. 14 Brands & their Processes
    # 11 single-employee brands (78.6%) + 3 multi-employee brands (21.4%)
    brand_specs = [
        # Single-employee brands
        (
            "Zest",
            [
                ("CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
                ("ACC", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
            ],
        ),
        (
            "Kaya Botanics",
            [
                ("CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
                ("Retention", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
            ],
        ),
        (
            "VedaGlow",
            [
                ("CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
                ("NDR", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
            ],
        ),
        (
            "Noor Skincare",
            [
                ("CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
                ("ACC", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
            ],
        ),
        (
            "TerraBrew",
            [
                ("CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
                ("NDR", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
            ],
        ),
        (
            "Saffron & Co",
            [
                ("CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
                ("Retention", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
            ],
        ),
        (
            "Mitti Home",
            [
                ("CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
            ],
        ),
        (
            "Pebble Pets",
            [
                ("CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
            ],
        ),
        (
            "Kora Apparel",
            [
                ("CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
                ("NDR", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
            ],
        ),
        (
            # Deliberate unsolvable conflict: single employee on ALL_365 process
            "Aarav Nutrition",
            [
                ("CS", CalendarType.ALL_365, 1, {}),
            ],
        ),
        (
            "Loom & Leaf",
            [
                ("CS", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
                ("ACC", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
            ],
        ),
        # Multi-employee brands
        (
            "AuraFit",
            [
                ("CS", CalendarType.ALL_365, 1, {"0": 2}),  # Mondays require 2 staff
                ("ACC", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
                ("NDR", CalendarType.ALL_EXCEPT_HOLIDAYS, 1, {}),
            ],
        ),
        (
            "VelvetCare",
            [
                ("CS", CalendarType.ALL_365, 2, {}),  # 3 assigned, needs 2 daily
                ("ACC", CalendarType.ALL_EXCEPT_HOLIDAYS, 1, {}),
                ("NDR", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
            ],
        ),
        (
            "UrbanSpice",
            [
                ("CS", CalendarType.ALL_EXCEPT_HOLIDAYS, 1, {}),
                ("Retention", CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS, 1, {}),
            ],
        ),
    ]

    proc_map: dict[tuple[str, str], Process] = {}
    for brand_name, procs in brand_specs:
        brand = Brand(name=brand_name)
        db.session.add(brand)
        db.session.flush()
        for proc_name, cal_type, min_default, overrides in procs:
            proc = Process(
                brand_id=brand.id,
                name=proc_name,
                calendar_type=cal_type.value,
                min_staff_default=min_default,
                min_staff_overrides=overrides,
            )
            db.session.add(proc)
            db.session.flush()
            proc_map[(brand_name, proc_name)] = proc

    # 4. Assignments (single-employee brands, multi-employee brands, multi-brand employees)
    assignment_specs = [
        # Single-employee brands
        ("Riya Sharma", "Zest", "CS", 60.0),
        ("Riya Sharma", "Zest", "ACC", 40.0),
        ("Rohan Mehta", "Kaya Botanics", "CS", 60.0),
        ("Rohan Mehta", "Kaya Botanics", "Retention", 40.0),
        ("Sneha Patel", "VedaGlow", "CS", 60.0),
        ("Sneha Patel", "VedaGlow", "NDR", 40.0),
        ("Devika Rao", "Noor Skincare", "CS", 60.0),
        ("Devika Rao", "Noor Skincare", "ACC", 40.0),
        ("Siddharth Verma", "TerraBrew", "CS", 60.0),
        ("Siddharth Verma", "TerraBrew", "NDR", 40.0),
        ("Ananya Joshi", "Saffron & Co", "CS", 35.0),
        ("Ananya Joshi", "Saffron & Co", "Retention", 25.0),
        ("Meera Krishnan", "Mitti Home", "CS", 50.0),
        ("Meera Krishnan", "Pebble Pets", "CS", 50.0),
        ("Harshvardhan Singh", "Kora Apparel", "CS", 60.0),
        ("Harshvardhan Singh", "Kora Apparel", "NDR", 40.0),
        ("Vikram Deshmukh", "Aarav Nutrition", "CS", 100.0),
        ("Tanvi Kulkarni", "Loom & Leaf", "CS", 60.0),
        ("Tanvi Kulkarni", "Loom & Leaf", "ACC", 40.0),
        # Multi-employee brand: AuraFit (3 employees, shared CS & NDR)
        ("Arjun Nair", "AuraFit", "CS", 60.0),
        ("Nikhil Kapoor", "AuraFit", "CS", 50.0),
        ("Nikhil Kapoor", "AuraFit", "ACC", 50.0),
        ("Kabir Malhotra", "AuraFit", "NDR", 50.0),
        ("Arjun Nair", "AuraFit", "NDR", 30.0),
        # Multi-employee brand: VelvetCare (3 employees on CS needing 2; Ananya multi-brand)
        ("Priya Iyer", "VelvetCare", "CS", 70.0),
        ("Priya Iyer", "VelvetCare", "ACC", 30.0),
        ("Deepak Menon", "VelvetCare", "CS", 70.0),
        ("Deepak Menon", "VelvetCare", "NDR", 30.0),
        ("Ishita Bose", "VelvetCare", "CS", 100.0),
        ("Ananya Joshi", "VelvetCare", "ACC", 40.0),
        # Multi-employee brand: UrbanSpice (2 employees, Kabir multi-brand)
        ("Kabir Malhotra", "UrbanSpice", "CS", 50.0),
        ("Zoya Khan", "UrbanSpice", "CS", 70.0),
        ("Aditi Chatterjee", "UrbanSpice", "Retention", 100.0),
    ]

    for emp_name, brand_name, proc_name, alloc in assignment_specs:
        db.session.add(
            Assignment(
                employee_id=emp_by_name[emp_name].id,
                process_id=proc_map[(brand_name, proc_name)].id,
                allocation_pct=alloc,
            )
        )

    # 5. Indian public holidays
    holidays = [
        Holiday(date=date(2026, 12, 18), name="Guru Ghasidas Jayanti", scope="company-wide"),
        Holiday(date=date(2026, 12, 25), name="Christmas Day", scope="company-wide"),
        Holiday(date=date(2027, 1, 1), name="New Year's Day", scope="company-wide"),
        Holiday(date=date(2027, 1, 26), name="Republic Day", scope="company-wide"),
    ]
    db.session.add_all(holidays)

    # 6. Planned leaves
    leaves = [
        Leave(
            employee_id=emp_by_name["Priya Iyer"].id,
            start_date=date(2026, 12, 9),
            end_date=date(2026, 12, 10),
            status="approved",
            reason="Family event",
        ),
        Leave(
            employee_id=emp_by_name["Nikhil Kapoor"].id,
            start_date=date(2026, 12, 22),
            end_date=date(2026, 12, 23),
            status="approved",
            reason="Personal travel",
        ),
        Leave(
            employee_id=emp_by_name["Riya Sharma"].id,
            start_date=date(2026, 12, 15),
            end_date=date(2026, 12, 15),
            status="pending",
            reason="Medical appointment (pending approval)",
        ),
    ]
    db.session.add_all(leaves)

    # 7. Comp-offs (entitlements + scheduled day)
    comp_offs = [
        CompOff(
            employee_id=emp_by_name["Ishita Bose"].id,
            date=date(2026, 12, 12),
            status="approved",
            reason="Comp-off for Diwali holiday shift",
        ),
        CompOff(
            employee_id=emp_by_name["Arjun Nair"].id,
            date=date(2026, 12, 29),
            status="earned",
            reason="Entitlement for working 2026-12-18 and 2026-12-25",
        ),
        CompOff(
            employee_id=emp_by_name["Nikhil Kapoor"].id,
            date=date(2026, 12, 30),
            status="earned",
            reason="Entitlement for working 2026-12-18 and 2026-12-25",
        ),
    ]
    db.session.add_all(comp_offs)

    db.session.commit()

    return {
        "pods": Pod.query.count(),
        "employees": Employee.query.count(),
        "brands": Brand.query.count(),
        "processes": Process.query.count(),
        "assignments": Assignment.query.count(),
    }


def main() -> None:
    from app import create_app

    parser = argparse.ArgumentParser(description="Seed Smart Roster database.")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Clear existing data before seeding.",
    )
    args = parser.parse_args()
    app = create_app()
    with app.app_context():
        summary = seed_database(reset=args.reset)
        print(f"Seed complete: {summary}")


if __name__ == "__main__":
    main()
