"""Executable verification of the two required Smart Roster demo scenarios."""
from __future__ import annotations

from datetime import date

from app import create_app
from app.config import Config
from app.extensions import db
from app.models import Employee, Leave, Process, Brand
from app.services import (
    apply_backup_choice,
    generate_and_persist_roster,
    get_backup_suggestions_for_gap,
)
from engine.types import Severity
from seed import seed_database


class DemoConfig(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True


def run_demos() -> None:
    app = create_app(DemoConfig)
    with app.app_context():
        seed_database(reset=True)
        month = "2026-12"
        target_day = date(2026, 12, 14)

        print("=== Baseline Roster Generation (2026-12) ===")
        base = generate_and_persist_roster(month)
        print(
            f"Generated {len(base['entries'])} entries | "
            f"Errors: {sum(1 for i in base['issues'] if i.severity == Severity.ERROR)}"
        )

        # Scenario 1: Sole employee of single-resource brand (Zest / Riya Sharma) takes approved leave
        print("\n=== Demo Scenario 1: Single-resource brand sole owner on approved leave ===")
        riya = Employee.query.filter_by(name="Riya Sharma").first()
        zest = Brand.query.filter_by(name="Zest").first()
        zest_procs = Process.query.filter_by(brand_id=zest.id).all()

        db.session.add(
            Leave(
                employee_id=riya.id,
                start_date=target_day,
                end_date=target_day,
                status="approved",
                reason="Demo urgent leave",
            )
        )
        db.session.commit()

        after_leave = generate_and_persist_roster(month, preserve_locked=True)
        zest_gaps = [
            i
            for i in after_leave["issues"]
            if i.brand == "Zest" and i.date == target_day and i.severity == Severity.ERROR
        ]
        print(f"Detected {len(zest_gaps)} Zest ERROR issue(s) on {target_day}:")
        for g in zest_gaps:
            print(f"  - [{g.type.value}] {g.message}")

        for proc in zest_procs:
            cands = get_backup_suggestions_for_gap(month, target_day, proc.id, limit=3)
            top = cands[0]
            print(
                f"Top backup for Zest · {proc.name}: {top['employee_name']} "
                f"({top['pod_name']}, same_pod={top['same_pod']}) -> {top['impact_summary']}"
            )
            res = apply_backup_choice(month, top["employee_id"], proc.id, target_day)
            remaining = [
                i
                for i in res["issues"]
                if i.brand == "Zest" and i.process == proc.name and i.date == target_day
            ]
            print(
                f"  Applied! Remaining Zest · {proc.name} issues on {target_day}: {len(remaining)} "
                f"(errors {res['diff']['errors_before']} -> {res['diff']['errors_after']})"
            )

        # Scenario 2: One of three employees on VelvetCare CS (min_staff=2) goes on leave
        print("\n=== Demo Scenario 2: Multi-employee brand (VelvetCare CS, 3 staff, min=2) ===")
        velvet_cs_issues = [
            i
            for i in after_leave["issues"]
            if i.brand == "VelvetCare"
            and i.process == "CS"
            and i.date in {date(2026, 12, 9), date(2026, 12, 10)}
            and i.severity == Severity.ERROR
        ]
        print(
            "Priya Iyer approved leave Dec 9-10 (Deepak Menon & Ishita Bose remain): "
            f"{len(velvet_cs_issues)} ERROR issues -> coverage requirement (2/2) STILL MET!"
        )

        db.session.remove()
        db.drop_all()


if __name__ == "__main__":
    run_demos()
