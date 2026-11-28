# Smart Roster Management System

A constraint-aware monthly roster planning, validation, and conflict-resolution system for CX/operations teams managing 35+ employees across multiple D2C brands, processes, and pods.

- **Live URL:** `https://smart-roster-0ph5.onrender.com`

---

## Features

- **Calendar-Separated Scheduling Engine:** Separates each process's operating calendar (`ALL_365`, `ALL_EXCEPT_HOLIDAYS`, `EXCEPT_SUNDAYS_AND_HOLIDAYS`, plus date/weekday `min_staff_overrides`) from individual employee working schedules.
- **Deterministic Month-Wide Weekly-Off Optimizer:** Pure-Python Dynamic Programming optimizer (`engine/generator.py`) places weekly offs across all weeks jointly—looking ahead across week boundaries and backward across month boundaries (`prior_working_streak`)—so no employee exceeds 6 consecutive working days unless genuinely forced by mandatory coverage or locked cells.
- **Honest Conflict Detection & Grouped Coverage Gaps:** `validate()` and `group_issues()` (`engine/validator.py`) aggregate duplicate coverage signals (`NO_COVERAGE`, `UNDER_STAFFED`, `LEAVE_VS_COVERAGE`, `SINGLE_POINT_OF_FAILURE`) by `(brand, process, date)` into unified **Coverage Gap** cards with plain-English causes, while keeping non-coverage alerts separate.
- **Ranked Backup Recommendations with Live Impact Preview:** `suggest_backups()` (`engine/backups.py`) ranks candidates (no new gaps > same pod > same brand > same process skill > already working > lowest workload) and simulates `validate()` before applying.
- **Interactive Multi-View UI & Admin CRUD:** Company Grid (with daily gap heatmap), Pod View, Brand Coverage (green/amber/red), Process Staffing, Employee Workload Summary, inline Cell Editor with lock toggles and before/after issue diffing, Draft/Publish workflow, CSV export, Change Log, and full CRUD for Pods, Employees, Brands, Processes, Assignments, Holidays, Leaves, Comp-Offs, and Rules.
- **Zero-Setup First Boot:** Automatically creates tables and idempotently seeds realistic data (December 2026, 35 employees, 5 pods, 14 brands, with Riya Sharma's Dec 15 leave pending) on first startup if the database is empty.

---

## Tech Stack & Architecture

- **Backend:** Python 3.12, Flask 3, Flask-SQLAlchemy, SQLAlchemy 2, SQLite (local) / PostgreSQL via `psycopg` (Render/production), `gunicorn` (Linux/Render) or `waitress` (Windows production test).
- **Frontend:** Jinja2 server-rendered templates + vanilla JavaScript (`app/static/app.js`) + CSS (`app/static/style.css`).
- **Pure-Python Scheduling Core (`engine/`):** Zero Flask or SQLAlchemy imports (enforced by AST test in `tests/test_models_and_seed.py`).

```text
smart-roster/
├── engine/                     # Pure-Python scheduling & validation core (no Flask/DB imports)
│   ├── types.py                # Domain dataclasses & enums (RosterProblem, Issue, IssueGroup, etc.)
│   ├── coverage.py             # Operating calendar, min_staff_overrides & prior_working_streak
│   ├── validator.py            # Hard/soft validation + group_issues() coverage-gap aggregation
│   ├── generator.py            # Month-wide DP weekly-off optimizer & coordinate-descent refinement
│   └── backups.py              # Candidate backup ranking & live validator impact simulation
├── app/                        # Flask + SQLAlchemy web layer
│   ├── config.py               # Env config, postgres:// -> postgresql+psycopg:// normalization
│   ├── models.py               # Relational models + load_problem_from_db() adapter
│   ├── services.py             # Persistence, issue diffing, CSV export, coverage matrix builders
│   ├── routes.py               # Views, JSON APIs, and /admin CRUD endpoints
│   ├── templates/              # Jinja2 templates & shared macros
│   └── static/                 # Stylesheet and interactive client JS
├── tests/                      # Pytest suite (unit + HTTP integration tests)
├── seed.py                     # Idempotent / --reset CLI seed script
├── demo_scenarios.py           # Executable walkthrough of core demo scenarios
├── render.yaml                 # Render Blueprint (Web Service + Free PostgreSQL)
├── Procfile                    # Gunicorn start command
└── runtime.txt                 # Pinned Python 3.12.8
```

---

## Local Setup & Run Instructions

### Windows (PowerShell)

```powershell
git clone <your-repo-url>
cd smart-roster
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
Copy-Item .env.example .env
python seed.py --reset
python run.py
```

For production-style serving on Windows (since `gunicorn` requires Unix):

```powershell
waitress-serve --host=127.0.0.1 --port=5000 --call app:create_app
```

### macOS / Linux

```bash
git clone <your-repo-url>
cd smart-roster
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
python seed.py --reset
python run.py
```

Or with Gunicorn:

```bash
gunicorn "app:create_app()" --bind 0.0.0.0:5000
```

Open `http://127.0.0.1:5000` in your browser.

---

## Running Tests & Demo Script

Run the full unit and integration test suite:

```bash
python -m pytest -v
```

Run the scripted demo scenarios against an isolated in-memory database:

```bash
python demo_scenarios.py
```

---

## Assumptions (From Implementation)

1. **Daily Shift Model:** Each `(employee, date)` cell holds one daily status (`WORKING`, `WEEKLY_OFF`, `HOLIDAY_OFF`, `LEAVE`, or `COMP_OFF`) rather than multiple intraday shift windows.
2. **Weekly Offs & ISO Weeks:** Weeks are grouped by ISO calendar week (Monday–Sunday). Full weeks (`>= 6` days in the month, unless 100% excused by leave/holiday/comp-off) receive `employee.weekly_off_count` (default `1`) weekly offs; partial weeks (`< 6` days) take `0` offs unless needed to avoid exceeding `max_consecutive_working_days`.
3. **Max 6 Consecutive Working Days:** Configured via `RuleConfig.max_consecutive_working_days = 6`. Leaves (`LEAVE`), public holiday offs (`HOLIDAY_OFF`), comp-offs (`COMP_OFF`), and weekly offs (`WEEKLY_OFF`) all break a working streak. Cross-month streaks look back at trailing `WORKING` days in the prior month's `RosterEntry` rows (starting at `0` if none exist).
4. **Operating Calendars:** `required_coverage(process, date, holidays)` returns `0` when closed (`ALL_EXCEPT_HOLIDAYS` closed on company-wide holidays; `EXCEPT_SUNDAYS_AND_HOLIDAYS` closed on Sundays and company-wide holidays; `ALL_365` always open) and otherwise resolves `min_staff_overrides` (ISO date key -> weekday key/name -> `min_staff_default`).
5. **Holiday Work & Comp-Offs:** Employees default to `HOLIDAY_OFF` on company-wide holidays unless assigned to an operating `ALL_365` process. Working on a holiday for an `ALL_365` process automatically earns a `CompOff` record (`status="earned"`).
6. **Concurrent Load Limits:** A `WORKING` employee counts toward all their operating assigned processes that day, subject to `RuleConfig` caps: `max_processes_per_day = 4`, `max_brands_per_day = 2`, and combined `allocation_pct <= 100%`.
7. **Backup Candidate Ranking:** `suggest_backups()` excludes employees on approved leave/comp-off and ranks candidates by: (1) introduces no new errors (`creates_new_gap == False`), (2) net error reduction, (3) same pod before other pods, (4) already assigned to the same brand, (5) same process name/skill, (6) already `WORKING` vs `WEEKLY_OFF` (if `WEEKLY_OFF`, applying moves the displaced off within the same week), and (7) lowest daily workload.

---

## Demo Scenarios Walkthrough

1. **Aarav Nutrition Infeasible Case (Pre-seeded):** `Aarav Nutrition` has 1 assigned employee (`Vikram Deshmukh`) on an `ALL_365` `CS` process. Because Vikram must take 1 weekly off per week, Sundays `Dec 6, 13, 20, 27` appear as 4 `COVERAGE GAP` cards (`0 of 1 required staff`). The generator never hides this conflict.
2. **Nikhil Kapoor / AuraFit Approved Leave (Pre-seeded):** `Nikhil Kapoor` has an approved leave on `Dec 22–23` while owning `AuraFit · ACC`. Those 2 days appear as `COVERAGE GAP` cards (`0 of 1 required staff`); clicking **Suggest Backups** lets you assign a free `Pod Beta` backup cleanly.
3. **VelvetCare Multi-Employee Leave Resilience (Pre-seeded):** `VelvetCare · CS` (`ALL_365`, `min_staff_default=2`) is shared by 3 employees (`Priya Iyer`, `Deepak Menon`, `Ishita Bose`). Even with `Priya Iyer` on approved leave `Dec 9–10`, `Deepak` and `Ishita` keep **Brand Coverage** green (`2/2`) with 0 errors.
4. **Riya Sharma / Zest Leave & Backup Resolution:** In **Admin & Rules -> Leaves**, `Riya Sharma` has a `pending` leave on `2026-12-15` (or add an approved leave on `2026-12-14`). Click **Approve**, go to **Company**, click **Regenerate Unlocked**, filter Issues by Brand `Zest`, click **Suggest Backups**, and click **Apply** on the top `Pod Alpha` candidate (`Aakash Gupta` / floater) to clear the gap.
5. **Cell Edit & Lock Preservation:** Click any `W` or `WO` cell in Company View, change its status with **Lock cell** checked, click **Save & Re-validate** to inspect the live before/after issue diff banner, then click **Regenerate Unlocked** to verify locked manual edits are preserved.

---

## Tell Us How You Think

### 1. How are employees, brands, processes, pods, and relationships modelled?
`Pod` groups `Employee` records and holds a nullable `lead_employee_id` (`use_alter=True` FK so SQLite and PostgreSQL schema creation have no circular dependency). `Brand` owns `Process` rows, each defining its own `calendar_type`, `min_staff_default`, and `min_staff_overrides` JSON. `Assignment` is a many-to-many join between `Employee` and `Process` with optional `allocation_pct`, enabling single-resource brands, multi-employee shared processes, and multi-brand employees without hardcoding.  
`[ADD YOUR OWN WORDS: Why this schema fits D2C CX ops and any trade-offs you considered.]`

### 2. How is a roster generated and how is constraint satisfaction checked?
`generate_roster()` locks any `locked=True` cells, pre-fills approved `Leave`, `CompOff`, and `HOLIDAY_OFF` (for non-`ALL_365` staff), computes `required_coverage()` per `(process, date)`, orders employees most-constrained first (sole brand owners first), and runs an exact month-wide Dynamic Programming pass (`_optimize_employee_weekly_offs()`) per employee followed by coordinate-descent refinement for shared processes. Every result is passed through `validate()`, which independently checks coverage, leaves/comp-offs, holiday comp-off entitlements, daily overload, consecutive streaks, weekly-off counts, and preferences.  
`[ADD YOUR OWN WORDS: Explain why separating generator and validator builds trust in the output.]`

### 3. How are single-resource vs. multi-employee brands handled?
Single-resource brands have one employee covering all their processes; the optimizer schedules them first so their weekly offs land on closed days (e.g., Sundays for `EXCEPT_SUNDAYS_AND_HOLIDAYS`). Multi-employee brands share processes across 2–3 assignees, allowing staggered weekly offs and graceful absorption of planned leaves whenever `assignees > min_staff`.  
`[ADD YOUR OWN WORDS: Share how you'd advise ops managers on staffing single-resource accounts.]`

### 4. What happens when a sole-owner employee is unavailable on a required day?
Whether due to an approved leave (`Riya Sharma` on `Zest`) or an `ALL_365` calendar (`Vikram Deshmukh` on `Aarav Nutrition`), `generate_roster()` respects the leave/weekly off and `validate()` immediately emits `NO_COVERAGE`, `SINGLE_POINT_OF_FAILURE`, and `LEAVE_VS_COVERAGE`, which `group_issues()` collapses into one **Coverage Gap** card with a **Suggest Backups** action.  
`[ADD YOUR OWN WORDS: Describe the operational workflow for resolving single-owner gaps.]`

### 5. How are conflicts and insufficient staffing handled?
Infeasible schedules are never silently hidden or marked valid (`feasible=False` whenever any `ERROR` exists). `group_issues()` groups redundant coverage signals by `(brand, process, date)` so the **Hard Errors** KPI reflects distinct actionable gaps (`6` distinct gaps vs `16` raw signals in the December 2026 seed) while preserving every raw signal, grid cell error ring, **Jump to Cell**, and **Suggest Backups**.  
`[ADD YOUR OWN WORDS: Comment on signal-to-noise in ops dashboards.]`

### 6. What is automated vs. left to the human, and why?
Calendar math, fixed leave/holiday placement, streak-safe weekly-off optimization, holiday comp-off grants, constraint checking, and backup impact simulation are automated because humans miss cross-week and cross-brand interactions at 35+ staff. Approving leaves, overriding/locking cells, choosing which backup employee steps in, and publishing a roster remain human decisions because client context and ad-hoc cross-training sit outside database rows.  
`[ADD YOUR OWN WORDS: Add your philosophy on human-in-the-loop operations tools.]`

### 7. What changes if the team and brand count double?
At ~70 employees and ~28 brands (~2,170 cells/month), the pure-Python DP and coordinate-descent engine still executes well under a second. The main upgrades needed would be incremental validation on single-cell edits (re-evaluating only the affected employee and their shared brands), paginated/pod-grouped rendering in the Company grid, and background job execution for full-company rebuilds.  
`[ADD YOUR OWN WORDS: Mention any DB indexing or UI filtering improvements you'd prioritize.]`

### 8. What would you improve with one more week?
Add time-bounded temporary backup assignments (`start_date`–`end_date` on `Assignment` instead of permanent assignments), support an optional OR-Tools CP-SAT solver behind the same `engine/` interface for global multi-pod optimality, add full cross-month lookahead chaining when regenerating consecutive months, and add role-based views/auth for Pod Leads vs. Ops Managers.  
`[ADD YOUR OWN WORDS: Add 1–2 product features you'd personally ship next.]`
