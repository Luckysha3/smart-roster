from __future__ import annotations

import json
import re
from datetime import date

from flask import (
    Blueprint,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from app.extensions import db
from app.models import (
    Assignment,
    Brand,
    ChangeLog,
    CompOff,
    Employee,
    Holiday,
    Leave,
    Pod,
    Process,
    RuleConfig,
)
from app.services import (
    apply_backup_choice,
    build_view_context,
    default_month,
    ensure_roster_generated,
    export_roster_csv,
    generate_and_persist_roster,
    get_backup_suggestions_for_gap,
    get_or_create_version,
    log_change,
    update_roster_cell,
    load_entries_for_month,
)
from app.models import load_problem_from_db
from engine.coverage import month_dates
from engine.types import CalendarType, RosterStatus, Severity
from engine.validator import validate

bp = Blueprint("main", __name__)

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _selected_month() -> str:
    raw = (request.args.get("month") or request.form.get("month") or "").strip()
    if _MONTH_RE.match(raw):
        return raw
    return default_month()


def _base_template_ctx(month: str) -> dict:
    problem, entries, issues = ensure_roster_generated(month)
    view_ctx = build_view_context(month, problem, entries, issues)
    version = get_or_create_version(month)
    return {
        "problem": problem,
        "entries": entries,
        "issues": issues,
        "issues_json": [i.to_dict() for i in issues],
        "version": version,
        "statuses": [s.value for s in RosterStatus],
        "calendar_types": [c.value for c in CalendarType],
        **view_ctx,
    }


@bp.route("/")
def index():
    return redirect(url_for("main.company_view", month=_selected_month()))


@bp.route("/roster")
def company_view():
    month = _selected_month()
    ctx = _base_template_ctx(month)
    return render_template("company.html", active_tab="company", **ctx)


@bp.route("/views/pod")
def pod_view():
    month = _selected_month()
    ctx = _base_template_ctx(month)
    selected_pod_id = request.args.get("pod_id", type=int)
    if selected_pod_id is None and ctx["problem"].pods:
        selected_pod_id = ctx["problem"].pods[0].id
    ctx["selected_pod_id"] = selected_pod_id
    ctx["active_tab"] = "pod"
    return render_template("pod.html", **ctx)


@bp.route("/views/brand")
def brand_view():
    month = _selected_month()
    ctx = _base_template_ctx(month)
    selected_brand_id = request.args.get("brand_id", type=int)
    ctx["selected_brand_id"] = selected_brand_id
    ctx["active_tab"] = "brand"
    return render_template("brand.html", **ctx)


@bp.route("/views/process")
def process_view():
    month = _selected_month()
    ctx = _base_template_ctx(month)
    ctx["active_tab"] = "process"
    return render_template("process.html", **ctx)


@bp.route("/views/employee")
def employee_view():
    month = _selected_month()
    ctx = _base_template_ctx(month)
    selected_emp_id = request.args.get("employee_id", type=int)
    ctx["selected_emp_id"] = selected_emp_id
    ctx["active_tab"] = "employee"
    return render_template("employee.html", **ctx)


@bp.route("/export/<month>.csv")
def export_csv(month: str):
    if not _MONTH_RE.match(month):
        return Response("Invalid month format", status=400)
    csv_text = export_roster_csv(month)
    return Response(
        csv_text,
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=roster-{month}.csv"},
    )


# ---------------------------------------------------------------------------
# Interactive Roster APIs (JSON)
# ---------------------------------------------------------------------------


@bp.route("/api/roster/generate", methods=["POST"])
def api_generate_roster():
    data = request.get_json(silent=True) or {}
    month = (data.get("month") or default_month()).strip()
    if not _MONTH_RE.match(month):
        return jsonify({"error": "Invalid month format; expected YYYY-MM."}), 400
    preserve_locked = bool(data.get("preserve_locked", True))
    res = generate_and_persist_roster(month, preserve_locked=preserve_locked)
    return jsonify(
        {
            "month": month,
            "feasible": res["feasible"],
            "error_count": sum(1 for g in res["grouped_issues"] if g.severity == Severity.ERROR),
            "raw_error_count": sum(1 for i in res["issues"] if i.severity == Severity.ERROR),
            "warning_count": sum(1 for i in res["issues"] if i.severity == Severity.WARNING),
            "issues": [i.to_dict() for i in res["issues"]],
            "grouped_issues": [g.to_dict() for g in res["grouped_issues"]],
            "diff": res["diff"],
        }
    )


@bp.route("/api/roster/cell", methods=["POST"])
def api_update_cell():
    data = request.get_json(silent=True) or {}
    month = (data.get("month") or "").strip()
    employee_id = data.get("employee_id")
    date_str = (data.get("date") or "").strip()
    status_str = (data.get("status") or "").strip()
    locked = bool(data.get("locked", True))

    if not _MONTH_RE.match(month):
        return jsonify({"error": "Invalid month."}), 400
    try:
        emp_id = int(employee_id)
        target_date = date.fromisoformat(date_str)
        new_status = RosterStatus(status_str)
    except (TypeError, ValueError) as exc:
        return jsonify({"error": f"Invalid parameters: {exc}"}), 400

    res = update_roster_cell(month, emp_id, target_date, new_status, locked)
    return jsonify(
        {
            "entry": {
                "employee_id": res["entry"].employee_id,
                "date": res["entry"].date.isoformat(),
                "status": res["entry"].status.value,
                "locked": res["entry"].locked,
                "source": res["entry"].source,
            },
            "issues": [i.to_dict() for i in res["issues"]],
            "grouped_issues": [g.to_dict() for g in res["grouped_issues"]],
            "diff": res["diff"],
        }
    )


@bp.route("/api/roster/publish", methods=["POST"])
def api_publish_roster():
    data = request.get_json(silent=True) or {}
    month = (data.get("month") or default_month()).strip()
    action = (data.get("action") or "publish").strip()
    if not _MONTH_RE.match(month):
        return jsonify({"error": "Invalid month."}), 400

    version = get_or_create_version(month)
    if action == "publish":
        problem = load_problem_from_db(month)
        entries = load_entries_for_month(month)
        issues = validate(entries, problem, dates=month_dates(month))
        errors = [i for i in issues if i.severity == Severity.ERROR]
        if errors and not data.get("force"):
            return (
                jsonify(
                    {
                        "error": f"Cannot publish with {len(errors)} unresolved ERROR issue(s). Resolve gaps or pass force=true.",
                        "error_count": len(errors),
                    }
                ),
                409,
            )
        version.status = "published"
        log_change(month, "PUBLISH", f"Published roster for {month} (errors={len(errors)}).")
    else:
        version.status = "draft"
        log_change(month, "UNPUBLISH", f"Reverted roster for {month} to draft.")

    db.session.commit()
    return jsonify({"month": month, "status": version.status})


@bp.route("/api/backups", methods=["GET"])
def api_suggest_backups():
    month = (request.args.get("month") or default_month()).strip()
    date_str = (request.args.get("date") or "").strip()
    process_id = request.args.get("process_id", type=int)

    if not _MONTH_RE.match(month) or not date_str or process_id is None:
        return jsonify({"error": "month, date, and process_id are required."}), 400
    try:
        target_date = date.fromisoformat(date_str)
    except ValueError:
        return jsonify({"error": "Invalid date format."}), 400

    candidates = get_backup_suggestions_for_gap(month, target_date, process_id)
    return jsonify({"candidates": candidates})


@bp.route("/api/backups/apply", methods=["POST"])
def api_apply_backup():
    data = request.get_json(silent=True) or {}
    month = (data.get("month") or "").strip()
    date_str = (data.get("date") or "").strip()
    employee_id = data.get("employee_id")
    process_id = data.get("process_id")

    if not _MONTH_RE.match(month):
        return jsonify({"error": "Invalid month."}), 400
    try:
        target_date = date.fromisoformat(date_str)
        emp_id = int(employee_id)
        proc_id = int(process_id)
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid employee_id, process_id, or date."}), 400

    res = apply_backup_choice(month, emp_id, proc_id, target_date)
    return jsonify(
        {
            "issues": [i.to_dict() for i in res["issues"]],
            "grouped_issues": [g.to_dict() for g in res["grouped_issues"]],
            "diff": res["diff"],
        }
    )


# ---------------------------------------------------------------------------
# Admin & Rules CRUD
# ---------------------------------------------------------------------------


@bp.route("/admin")
def admin_view():
    month = _selected_month()
    tab = request.args.get("tab", "leaves")
    pods = Pod.query.order_by(Pod.name).all()
    employees = Employee.query.order_by(Employee.name).all()
    brands = Brand.query.order_by(Brand.name).all()
    processes = Process.query.join(Brand).order_by(Brand.name, Process.name).all()
    assignments = (
        Assignment.query.join(Employee)
        .join(Process)
        .order_by(Employee.name, Process.name)
        .all()
    )
    holidays = Holiday.query.order_by(Holiday.date).all()
    leaves = Leave.query.join(Employee).order_by(Leave.start_date.desc()).all()
    comp_offs = CompOff.query.join(Employee).order_by(CompOff.date.desc()).all()
    rules = RuleConfig.query.order_by(RuleConfig.key).all()
    logs = ChangeLog.query.order_by(ChangeLog.id.desc()).limit(50).all()

    return render_template(
        "admin.html",
        active_tab="admin",
        admin_tab=tab,
        month=month,
        pods=pods,
        employees=employees,
        brands=brands,
        processes=processes,
        assignments=assignments,
        holidays=holidays,
        leaves=leaves,
        comp_offs=comp_offs,
        rules=rules,
        logs=logs,
        calendar_types=[c.value for c in CalendarType],
    )


def _admin_redirect(tab: str):
    month = _selected_month()
    return redirect(url_for("main.admin_view", tab=tab, month=month))


@bp.route("/admin/pods", methods=["POST"])
def create_pod():
    name = (request.form.get("name") or "").strip()
    lead_id = request.form.get("lead_employee_id", type=int)
    if not name:
        flash("Pod name is required.", "error")
        return _admin_redirect("pods")
    if Pod.query.filter_by(name=name).first():
        flash(f"Pod '{name}' already exists.", "error")
        return _admin_redirect("pods")
    pod = Pod(name=name, lead_employee_id=lead_id)
    db.session.add(pod)
    db.session.flush()
    if lead_id:
        emp = db.session.get(Employee, lead_id)
        if emp:
            emp.is_pod_lead = True
            emp.pod_id = pod.id
    db.session.commit()
    flash(f"Created pod '{name}'.", "success")
    return _admin_redirect("pods")


@bp.route("/admin/pods/<int:pod_id>/update", methods=["POST"])
def update_pod(pod_id: int):
    pod = db.get_or_404(Pod, pod_id)
    name = (request.form.get("name") or "").strip()
    lead_id = request.form.get("lead_employee_id", type=int)
    if name:
        pod.name = name
    if pod.lead_employee_id and pod.lead_employee_id != lead_id:
        old_lead = db.session.get(Employee, pod.lead_employee_id)
        if old_lead:
            old_lead.is_pod_lead = False
    pod.lead_employee_id = lead_id
    if lead_id:
        new_lead = db.session.get(Employee, lead_id)
        if new_lead:
            new_lead.is_pod_lead = True
            new_lead.pod_id = pod.id
    db.session.commit()
    flash(f"Updated pod '{pod.name}'.", "success")
    return _admin_redirect("pods")


@bp.route("/admin/pods/<int:pod_id>/delete", methods=["POST"])
def delete_pod(pod_id: int):
    pod = db.get_or_404(Pod, pod_id)
    for emp in pod.employees:
        emp.pod_id = None
        emp.is_pod_lead = False
    pod.lead_employee_id = None
    db.session.delete(pod)
    db.session.commit()
    flash(f"Deleted pod '{pod.name}'.", "success")
    return _admin_redirect("pods")


def _parse_preferred_days(raw: str | None) -> list[int]:
    if not raw:
        return []
    days: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            val = int(part)
            if 0 <= val <= 6 and val not in days:
                days.append(val)
    return days


@bp.route("/admin/employees", methods=["POST"])
def create_employee():
    name = (request.form.get("name") or "").strip()
    pod_id = request.form.get("pod_id", type=int)
    is_pod_lead = bool(request.form.get("is_pod_lead"))
    weekly_off_count = request.form.get("weekly_off_count", default=1, type=int)
    preferred_off_days = _parse_preferred_days(request.form.get("preferred_off_days"))
    if not name:
        flash("Employee name is required.", "error")
        return _admin_redirect("employees")
    emp = Employee(
        name=name,
        pod_id=pod_id,
        is_pod_lead=is_pod_lead,
        weekly_off_count=max(0, weekly_off_count),
        preferred_off_days=preferred_off_days,
        active=True,
    )
    db.session.add(emp)
    db.session.flush()
    if is_pod_lead and pod_id:
        pod = db.session.get(Pod, pod_id)
        if pod:
            pod.lead_employee_id = emp.id
    db.session.commit()
    flash(f"Added employee '{name}'.", "success")
    return _admin_redirect("employees")


@bp.route("/admin/employees/<int:emp_id>/update", methods=["POST"])
def update_employee(emp_id: int):
    emp = db.get_or_404(Employee, emp_id)
    name = (request.form.get("name") or "").strip()
    if name:
        emp.name = name
    emp.pod_id = request.form.get("pod_id", type=int)
    emp.weekly_off_count = max(0, request.form.get("weekly_off_count", default=1, type=int))
    emp.preferred_off_days = _parse_preferred_days(request.form.get("preferred_off_days"))
    emp.active = bool(request.form.get("active"))
    emp.is_pod_lead = bool(request.form.get("is_pod_lead"))
    db.session.commit()
    flash(f"Updated employee '{emp.name}'.", "success")
    return _admin_redirect("employees")


@bp.route("/admin/employees/<int:emp_id>/delete", methods=["POST"])
def delete_employee(emp_id: int):
    emp = db.get_or_404(Employee, emp_id)
    for pod in Pod.query.filter_by(lead_employee_id=emp.id).all():
        pod.lead_employee_id = None
    db.session.delete(emp)
    db.session.commit()
    flash(f"Removed employee '{emp.name}'.", "success")
    return _admin_redirect("employees")


@bp.route("/admin/brands", methods=["POST"])
def create_brand():
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Brand name is required.", "error")
        return _admin_redirect("brands")
    if Brand.query.filter_by(name=name).first():
        flash(f"Brand '{name}' already exists.", "error")
        return _admin_redirect("brands")
    db.session.add(Brand(name=name))
    db.session.commit()
    flash(f"Created brand '{name}'.", "success")
    return _admin_redirect("brands")


@bp.route("/admin/brands/<int:brand_id>/delete", methods=["POST"])
def delete_brand(brand_id: int):
    brand = db.get_or_404(Brand, brand_id)
    db.session.delete(brand)
    db.session.commit()
    flash(f"Deleted brand '{brand.name}'.", "success")
    return _admin_redirect("brands")


@bp.route("/admin/processes", methods=["POST"])
def create_process():
    brand_id = request.form.get("brand_id", type=int)
    name = (request.form.get("name") or "").strip()
    cal_type = (request.form.get("calendar_type") or CalendarType.EXCEPT_SUNDAYS_AND_HOLIDAYS.value).strip()
    min_staff = request.form.get("min_staff_default", default=1, type=int)
    overrides_raw = (request.form.get("min_staff_overrides") or "{}").strip()
    try:
        overrides = json.loads(overrides_raw) if overrides_raw else {}
        CalendarType(cal_type)
    except (ValueError, json.JSONDecodeError) as exc:
        flash(f"Invalid process data: {exc}", "error")
        return _admin_redirect("brands")

    if not brand_id or not name:
        flash("Brand and process name are required.", "error")
        return _admin_redirect("brands")

    db.session.add(
        Process(
            brand_id=brand_id,
            name=name,
            calendar_type=cal_type,
            min_staff_default=max(0, min_staff),
            min_staff_overrides=overrides,
        )
    )
    db.session.commit()
    flash(f"Created process '{name}'.", "success")
    return _admin_redirect("brands")


@bp.route("/admin/processes/<int:proc_id>/update", methods=["POST"])
def update_process(proc_id: int):
    proc = db.get_or_404(Process, proc_id)
    cal_type = (request.form.get("calendar_type") or proc.calendar_type).strip()
    min_staff = request.form.get("min_staff_default", default=proc.min_staff_default, type=int)
    overrides_raw = (request.form.get("min_staff_overrides") or "").strip()
    try:
        CalendarType(cal_type)
        if overrides_raw:
            proc.min_staff_overrides = json.loads(overrides_raw)
    except (ValueError, json.JSONDecodeError) as exc:
        flash(f"Invalid process update: {exc}", "error")
        return _admin_redirect("brands")
    proc.calendar_type = cal_type
    proc.min_staff_default = max(0, min_staff)
    db.session.commit()
    flash(f"Updated process '{proc.brand.name} · {proc.name}'.", "success")
    return _admin_redirect("brands")


@bp.route("/admin/processes/<int:proc_id>/delete", methods=["POST"])
def delete_process(proc_id: int):
    proc = db.get_or_404(Process, proc_id)
    db.session.delete(proc)
    db.session.commit()
    flash(f"Deleted process '{proc.name}'.", "success")
    return _admin_redirect("brands")


@bp.route("/admin/assignments", methods=["POST"])
def create_assignment():
    emp_id = request.form.get("employee_id", type=int)
    proc_id = request.form.get("process_id", type=int)
    alloc = request.form.get("allocation_pct", type=float)
    if not emp_id or not proc_id:
        flash("Employee and process are required.", "error")
        return _admin_redirect("assignments")
    if Assignment.query.filter_by(employee_id=emp_id, process_id=proc_id).first():
        flash("Assignment already exists.", "error")
        return _admin_redirect("assignments")
    db.session.add(Assignment(employee_id=emp_id, process_id=proc_id, allocation_pct=alloc))
    db.session.commit()
    flash("Assignment added.", "success")
    return _admin_redirect("assignments")


@bp.route("/admin/assignments/<int:assign_id>/delete", methods=["POST"])
def delete_assignment(assign_id: int):
    assign = db.get_or_404(Assignment, assign_id)
    db.session.delete(assign)
    db.session.commit()
    flash("Assignment removed.", "success")
    return _admin_redirect("assignments")


@bp.route("/admin/holidays", methods=["POST"])
def create_holiday():
    date_str = (request.form.get("date") or "").strip()
    name = (request.form.get("name") or "").strip()
    scope = (request.form.get("scope") or "company-wide").strip()
    try:
        h_date = date.fromisoformat(date_str)
    except ValueError:
        flash("Valid holiday date is required.", "error")
        return _admin_redirect("holidays")
    if not name:
        flash("Holiday name is required.", "error")
        return _admin_redirect("holidays")
    db.session.add(Holiday(date=h_date, name=name, scope=scope))
    db.session.commit()
    flash(f"Added holiday '{name}' ({h_date.isoformat()}).", "success")
    return _admin_redirect("holidays")


@bp.route("/admin/holidays/<int:holiday_id>/delete", methods=["POST"])
def delete_holiday(holiday_id: int):
    hol = db.get_or_404(Holiday, holiday_id)
    db.session.delete(hol)
    db.session.commit()
    flash("Holiday deleted.", "success")
    return _admin_redirect("holidays")


@bp.route("/admin/leaves", methods=["POST"])
def create_leave():
    emp_id = request.form.get("employee_id", type=int)
    start_str = (request.form.get("start_date") or "").strip()
    end_str = (request.form.get("end_date") or start_str).strip()
    status = (request.form.get("status") or "approved").strip()
    reason = (request.form.get("reason") or "").strip()
    try:
        start_d = date.fromisoformat(start_str)
        end_d = date.fromisoformat(end_str)
    except ValueError:
        flash("Valid start and end dates are required.", "error")
        return _admin_redirect("leaves")
    if not emp_id or end_d < start_d:
        flash("Select an employee and ensure end_date >= start_date.", "error")
        return _admin_redirect("leaves")

    lv = Leave(
        employee_id=emp_id,
        start_date=start_d,
        end_date=end_d,
        status=status if status in {"approved", "pending"} else "pending",
        reason=reason,
    )
    db.session.add(lv)
    month = start_d.strftime("%Y-%m")
    emp = db.session.get(Employee, emp_id)
    log_change(month, "LEAVE_ADDED", f"{emp.name if emp else emp_id}: {start_d}..{end_d} ({lv.status})")
    db.session.commit()
    flash(
        f"Leave saved for {emp.name if emp else emp_id} ({lv.status}). Click 'Regenerate Unlocked' on the roster to update schedule & check gaps.",
        "success",
    )
    return _admin_redirect("leaves")


@bp.route("/admin/leaves/<int:leave_id>/status", methods=["POST"])
def update_leave_status(leave_id: int):
    lv = db.get_or_404(Leave, leave_id)
    new_status = (request.form.get("status") or "approved").strip()
    if new_status in {"approved", "pending"}:
        lv.status = new_status
        db.session.commit()
        flash(f"Leave #{lv.id} marked {new_status}.", "success")
    return _admin_redirect("leaves")


@bp.route("/admin/leaves/<int:leave_id>/delete", methods=["POST"])
def delete_leave(leave_id: int):
    lv = db.get_or_404(Leave, leave_id)
    db.session.delete(lv)
    db.session.commit()
    flash("Leave deleted.", "success")
    return _admin_redirect("leaves")


@bp.route("/admin/comp-offs", methods=["POST"])
def create_comp_off():
    emp_id = request.form.get("employee_id", type=int)
    date_str = (request.form.get("date") or "").strip()
    status = (request.form.get("status") or "approved").strip()
    reason = (request.form.get("reason") or "").strip()
    try:
        co_date = date.fromisoformat(date_str)
    except ValueError:
        flash("Valid comp-off date is required.", "error")
        return _admin_redirect("comp_offs")
    if not emp_id:
        flash("Employee is required.", "error")
        return _admin_redirect("comp_offs")
    db.session.add(
        CompOff(employee_id=emp_id, date=co_date, status=status, reason=reason)
    )
    db.session.commit()
    flash("Comp-off recorded.", "success")
    return _admin_redirect("comp_offs")


@bp.route("/admin/comp-offs/<int:co_id>/delete", methods=["POST"])
def delete_comp_off(co_id: int):
    co = db.get_or_404(CompOff, co_id)
    db.session.delete(co)
    db.session.commit()
    flash("Comp-off deleted.", "success")
    return _admin_redirect("comp_offs")


@bp.route("/admin/rules", methods=["POST"])
def update_rules():
    for rule in RuleConfig.query.all():
        raw_val = request.form.get(f"rule_{rule.key}", type=int)
        if raw_val is not None and raw_val >= 1:
            rule.value = raw_val
    db.session.commit()
    flash("Scheduling rules updated.", "success")
    return _admin_redirect("rules")


@bp.route("/admin/reset-demo", methods=["POST"])
def reset_demo_data():
    from seed import seed_database

    db.session.remove()
    db.drop_all()
    db.create_all()
    seed_database(reset=False)
    log_change("2026-12", "RESET_DEMO", "Restored original December 2026 demo data.")
    db.session.commit()
    flash("Demo data restored", "success")
    return redirect(url_for("main.company_view", month="2026-12"))
