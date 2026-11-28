import ast
from pathlib import Path

from app import create_app
from app.config import Config
from app.extensions import db
from app.models import (
    Assignment,
    Brand,
    Employee,
    Pod,
    Process,
    load_problem_from_db,
)
from engine.coverage import compute_coverage_matrix, month_dates
from seed import seed_database


class TestConfig(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True


def test_engine_has_no_flask_or_db_imports():
    engine_dir = Path(__file__).resolve().parent.parent / "engine"
    forbidden = {"flask", "flask_sqlalchemy", "sqlalchemy", "app"}
    for py_file in engine_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top not in forbidden, f"{py_file.name} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                assert top not in forbidden, f"{py_file.name} imports from {node.module}"


def test_seed_structure_and_db_to_engine_adapter():
    app = create_app(TestConfig)
    with app.app_context():
        summary = seed_database(reset=True)
        assert summary["pods"] == 5
        assert summary["employees"] == 35
        assert summary["brands"] == 14

        pods = Pod.query.all()
        assert all(p.lead_employee_id is not None for p in pods)
        assert Employee.query.filter_by(is_pod_lead=True).count() == 5

        # Count single-employee vs multi-employee brands
        single_brands = 0
        multi_brands = 0
        for brand in Brand.query.all():
            emp_ids = {
                a.employee_id
                for proc in brand.processes
                for a in proc.assignments
            }
            if len(emp_ids) == 1:
                single_brands += 1
            elif len(emp_ids) >= 2:
                multi_brands += 1

        assert single_brands == 11
        assert multi_brands == 3

        # At least 2 employees covering multiple brands
        multi_brand_emps = 0
        for emp in Employee.query.all():
            brand_ids = {a.process.brand_id for a in emp.assignments}
            if len(brand_ids) >= 2:
                multi_brand_emps += 1
        assert multi_brand_emps >= 2

        # At least one process shared by 2+ employees
        shared_procs = [
            p for p in Process.query.all() if Assignment.query.filter_by(process_id=p.id).count() >= 2
        ]
        assert len(shared_procs) >= 1

        # Load into pure-Python engine problem and compute coverage
        problem = load_problem_from_db("2026-12")
        days = month_dates("2026-12")
        matrix = compute_coverage_matrix(problem.processes, days, problem.holidays)
        assert len(matrix) == len(problem.processes) * len(days)

        db.session.remove()
        db.drop_all()
