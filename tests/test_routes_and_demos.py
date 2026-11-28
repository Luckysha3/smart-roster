from datetime import date

from app import create_app
from app.config import Config
from app.extensions import db
from app.models import Brand, Employee, Leave, Process
from seed import seed_database


class TestAppConfig(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True


def _make_client():
    app = create_app(TestAppConfig)
    with app.app_context():
        seed_database(reset=True)
    return app, app.test_client()


def test_views_and_csv_export_render_cleanly():
    app, client = _make_client()
    for path in [
        "/roster?month=2026-12",
        "/views/pod?month=2026-12",
        "/views/brand?month=2026-12",
        "/views/process?month=2026-12",
        "/views/employee?month=2026-12",
        "/admin?month=2026-12",
        "/export/2026-12.csv",
    ]:
        resp = client.get(path)
        assert resp.status_code == 200, f"GET {path} returned {resp.status_code}"

    with app.app_context():
        db.session.remove()
        db.drop_all()


def test_cell_edit_lock_and_regeneration_diff():
    app, client = _make_client()
    client.post("/api/roster/generate", json={"month": "2026-12", "preserve_locked": False})

    with app.app_context():
        riya = Employee.query.filter_by(name="Riya Sharma").first()
        riya_id = riya.id

    # Edit Riya on Mon 2026-12-14 to WEEKLY_OFF (locked) -> creates Zest coverage gap
    res = client.post(
        "/api/roster/cell",
        json={
            "month": "2026-12",
            "employee_id": riya_id,
            "date": "2026-12-14",
            "status": "WEEKLY_OFF",
            "locked": True,
        },
    )
    assert res.status_code == 200
    payload = res.get_json()
    assert payload["entry"]["locked"] is True
    assert "Zest" in payload["diff"]["affected_brands"]
    assert payload["diff"]["errors_after"] > payload["diff"]["errors_before"]

    # Regenerate unlocked -> locked cell stays WEEKLY_OFF
    regen = client.post(
        "/api/roster/generate",
        json={"month": "2026-12", "preserve_locked": True},
    )
    assert regen.status_code == 200
    regen_data = regen.get_json()
    assert any(
        i["brand"] == "Zest" and i["date"] == "2026-12-14"
        for i in regen_data["issues"]
    )

    with app.app_context():
        db.session.remove()
        db.drop_all()


def test_demo_scenarios_end_to_end_via_http():
    app, client = _make_client()
    client.post("/api/roster/generate", json={"month": "2026-12", "preserve_locked": False})

    with app.app_context():
        riya = Employee.query.filter_by(name="Riya Sharma").first()
        zest = Brand.query.filter_by(name="Zest").first()
        zest_cs = Process.query.filter_by(brand_id=zest.id, name="CS").first()
        zest_acc = Process.query.filter_by(brand_id=zest.id, name="ACC").first()

        db.session.add(
            Leave(
                employee_id=riya.id,
                start_date=date(2026, 12, 14),
                end_date=date(2026, 12, 14),
                status="approved",
                reason="Demo leave",
            )
        )
        db.session.commit()
        cs_id, acc_id = zest_cs.id, zest_acc.id

    regen = client.post("/api/roster/generate", json={"month": "2026-12", "preserve_locked": True}).get_json()
    # Scenario 1: Zest gap detected on 2026-12-14
    assert any(
        i["brand"] == "Zest" and i["type"] == "NO_COVERAGE" and i["date"] == "2026-12-14"
        for i in regen["issues"]
    )
    # Scenario 2: VelvetCare CS (3 staff, min=2) has NO error on Priya's approved leave Dec 9-10
    assert not any(
        i["brand"] == "VelvetCare"
        and i["process"] == "CS"
        and i["date"] in {"2026-12-09", "2026-12-10"}
        and i["severity"] == "ERROR"
        for i in regen["issues"]
    )

    # Apply top backup for Zest CS & ACC on 2026-12-14
    for proc_id in (cs_id, acc_id):
        b_resp = client.get(f"/api/backups?month=2026-12&date=2026-12-14&process_id={proc_id}").get_json()
        top_emp_id = b_resp["candidates"][0]["employee_id"]
        apply_resp = client.post(
            "/api/backups/apply",
            json={
                "month": "2026-12",
                "employee_id": top_emp_id,
                "process_id": proc_id,
                "date": "2026-12-14",
            },
        ).get_json()

    assert not any(
        i["brand"] == "Zest" and i["date"] == "2026-12-14"
        for i in apply_resp["issues"]
    )

    with app.app_context():
        db.session.remove()
        db.drop_all()


def test_no_employee_exceeds_six_consecutive_days():
    app, _ = _make_client()
    with app.app_context():
        from app.models import load_problem_from_db
        from engine.generator import generate_roster
        from engine.types import IssueType

        problem = load_problem_from_db("2026-12")
        result = generate_roster(problem)
        consec_issues = [
            i for i in result.issues if i.type == IssueType.CONSECUTIVE_DAYS_EXCEEDED
        ]
        assert consec_issues == [], f"Unexpected consecutive-day violations: {consec_issues}"

        # Also verify Aarav Nutrition infeasible case is still reported honestly
        assert result.feasible is False
        assert any(i.brand == "Aarav Nutrition" and i.type == IssueType.NO_COVERAGE for i in result.issues)

        db.session.remove()
        db.drop_all()


def test_wo_count_matches_grid():
    import re

    app, client = _make_client()
    client.post("/api/roster/generate", json={"month": "2026-12", "preserve_locked": False})
    html = client.get("/roster?month=2026-12").get_data(as_text=True)

    # Extract each employee row between <tr> and </tr> that contains emp-total-wo
    rows = re.findall(r"<tr>(.*?)</tr>", html, flags=re.DOTALL)
    emp_rows = [r for r in rows if "emp-total-wo" in r]
    assert len(emp_rows) == 35

    for row in emp_rows:
        visible_wo = len(re.findall(r'class="roster-cell st-WEEKLY_OFF\b', row))
        visible_w = len(re.findall(r'class="roster-cell st-WORKING\b', row))
        m_wo = re.search(r'class="emp-total-wo"[^>]*>(\d+)<', row)
        m_w = re.search(r'class="emp-total-w"[^>]*>(\d+)<', row)
        assert m_wo is not None and m_w is not None
        assert int(m_wo.group(1)) == visible_wo
        assert int(m_w.group(1)) == visible_w

    with app.app_context():
        db.session.remove()
        db.drop_all()


def test_grouped_issues_dec_2026_seed():
    app, client = _make_client()
    client.post("/api/roster/generate", json={"month": "2026-12", "preserve_locked": False})

    with app.app_context():
        from app.services import ensure_roster_generated
        from engine.types import Severity
        from engine.validator import group_issues

        problem, entries, raw_issues = ensure_roster_generated("2026-12")
        groups = group_issues(raw_issues, problem=problem, entries=entries)

        raw_errors = [i for i in raw_issues if i.severity == Severity.ERROR]
        grouped_errors = [g for g in groups if g.severity == Severity.ERROR]

        # 16 raw coverage-gap signals compress into 6 distinct Coverage Gap cards
        # (4 Aarav Nutrition Sundays + 2 AuraFit ACC leave days)
        assert len(raw_errors) == 16
        assert len(grouped_errors) == 6
        assert all(g.is_coverage_gap for g in grouped_errors)

        # Every original issue (errors + warnings) must still be represented in some group
        flattened = [iss for g in groups for iss in g.issues]
        assert len(flattened) == len(raw_issues)
        assert {(i.severity, i.type, i.brand, i.process, i.employee, i.date) for i in flattened} == {
            (i.severity, i.type, i.brand, i.process, i.employee, i.date) for i in raw_issues
        }

        # Non-coverage warnings remain individual rows
        warning_groups = [g for g in groups if g.severity == Severity.WARNING]
        assert len(warning_groups) == sum(1 for i in raw_issues if i.severity == Severity.WARNING)
        assert all(not g.is_coverage_gap for g in warning_groups)

        # Verify UI renders grouped error count (6) and raw count (16 raw)
        html = client.get("/roster?month=2026-12").get_data(as_text=True)
        assert 'id="kpi-errors">6<' in html
        assert "(16 raw)" in html

        db.session.remove()
        db.drop_all()


def test_auto_seed_on_fresh_empty_db_is_idempotent(tmp_path):
    from app.config import Config as BaseConfig

    db_file = tmp_path / "fresh_auto_seed.db"

    class FreshConfig(BaseConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_file.as_posix()}"
        TESTING = True
        AUTO_SEED = True

    app = create_app(FreshConfig)
    with app.app_context():
        assert Employee.query.count() == 35
        assert Brand.query.count() == 14
        riya = Employee.query.filter_by(name="Riya Sharma").first()
        riya_leave = Leave.query.filter_by(employee_id=riya.id).first()
        assert riya_leave is not None
        assert riya_leave.status == "pending"
        db.session.remove()

    # Booting a second time against the same DB must NOT duplicate rows
    app2 = create_app(FreshConfig)
    with app2.app_context():
        assert Employee.query.count() == 35
        assert Brand.query.count() == 14
        db.session.remove()

    client = app2.test_client()
    resp = client.get("/roster?month=2026-12")
    assert resp.status_code == 200
    assert "Aarav Nutrition" in resp.get_data(as_text=True)


def test_reset_demo_data_restores_original_state():
    from app.models import ChangeLog, RosterEntry

    app, client = _make_client()
    client.post("/api/roster/generate", json={"month": "2026-12", "preserve_locked": False})

    # Mutate state: lock a cell edit & approve Riya Sharma's pending leave
    with app.app_context():
        riya = Employee.query.filter_by(name="Riya Sharma").first()
        riya_id = riya.id
        riya_leave = Leave.query.filter_by(employee_id=riya_id).first()
        riya_leave_id = riya_leave.id

    client.post(
        "/api/roster/cell",
        json={
            "month": "2026-12",
            "employee_id": riya_id,
            "date": "2026-12-14",
            "status": "WEEKLY_OFF",
            "locked": True,
        },
    )
    client.post(f"/admin/leaves/{riya_leave_id}/status", data={"status": "approved"})

    # GET on reset route must not be allowed
    assert client.get("/admin/reset-demo").status_code == 405

    # POST resets everything, redirects to Company view with flash message
    resp = client.post("/admin/reset-demo", follow_redirects=True)
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Demo data restored" in html
    assert '<div class="value">35</div>' in html
    assert "14 / 27" in html
    assert 'id="kpi-errors">6<' in html
    assert "(16 raw)" in html

    with app.app_context():
        assert RosterEntry.query.filter_by(locked=True).count() == 0
        riya_after = Employee.query.filter_by(name="Riya Sharma").first()
        lv_after = Leave.query.filter_by(employee_id=riya_after.id).first()
        assert lv_after is not None and lv_after.status == "pending"
        assert ChangeLog.query.filter_by(action="RESET_DEMO").count() == 1
        db.session.remove()
        db.drop_all()


