# Smart Roster Management System

A constraint-aware monthly roster planning, validation, and conflict-resolution tool for CX/operations teams managing 35+ employees across multiple D2C brands, processes, and pods.

- **Live app:** https://smart-roster-0ph5.onrender.com
- **Repository:** https://github.com/Luckysha3/smart-roster

> **Note for reviewers:** The app runs on a free hosting tier, so the first load after a period of inactivity can take up to a minute. There is no login. To restore the original sample data at any time, go to **Admin & Rules**, scroll to the **Danger zone** at the bottom, and click **Reset demo data**. The starting state is December 2026 with 35 employees, 14 brands, and 6 hard errors (16 raw signals).

---

## Features

- **Operating calendar separated from employee schedule:** Each process has its own calendar (`ALL_365`, `ALL_EXCEPT_HOLIDAYS`, `EXCEPT_SUNDAYS_AND_HOLIDAYS`) plus optional date or weekday `min_staff_overrides`. The calendar says when coverage is required; the roster says who is working.
- **Month-wide weekly-off optimizer:** A deterministic Dynamic Programming optimizer (`engine/generator.py`) places weekly offs across the whole month. It looks across week boundaries and back into the previous month (`prior_working_streak`), so nobody works more than 6 consecutive days unless mandatory coverage or locked cells force it. In that case the violation is reported with a reason, not hidden.
- **Honest conflict detection with grouped coverage gaps:** `validate()` and `group_issues()` (`engine/validator.py`) merge duplicate signals (`NO_COVERAGE`, `UNDER_STAFFED`, `LEAVE_VS_COVERAGE`, `SINGLE_POINT_OF_FAILURE`) into one **Coverage Gap** card per (brand, process, date), with plain-English causes. Other alerts stay separate.
- **Ranked backup suggestions with impact preview:** `suggest_backups()` (`engine/backups.py`) ranks free candidates and simulates the validator before anything is applied.
- **Multiple views and admin editing:** Company grid with a daily gap row, Pod view, Brand coverage, Process staffing, Employee summary, inline cell editor with lock toggle and before/after issue diff, Draft/Publish status, CSV export, Change Log, and CRUD for pods, employees, brands, processes, assignments, holidays, leaves, comp-offs and rules.
- **Zero-setup first boot:** On first start with an empty database, the app creates tables and seeds the sample data automatically (idempotent).
- **Reset demo data:** One button restores the original sample data.

---

## Tech Stack & Architecture

- **Backend:** Python 3.12, Flask 3, Flask-SQLAlchemy, SQLAlchemy 2, SQLite locally, PostgreSQL (via `psycopg`) on Render, `gunicorn` in production, `waitress` for production-style testing on Windows.
- **Frontend:** Jinja2 server-rendered templates, vanilla JavaScript (`app/static/app.js`) and CSS (`app/static/style.css`).
- **Pure-Python scheduling core (`engine/`):** contains no Flask or SQLAlchemy imports. This is enforced by a test in `tests/test_models_and_seed.py`.

```text
smart-roster/
├── engine/                     # Pure-Python scheduling and validation core
│   ├── types.py                # Domain dataclasses and enums
│   ├── coverage.py             # Operating calendars, min_staff overrides, prior streaks
│   ├── validator.py            # Hard/soft validation and group_issues()
│   ├── generator.py            # Month-wide weekly-off optimizer
│   └── backups.py              # Backup ranking and impact simulation
├── app/                        # Flask + SQLAlchemy web layer
│   ├── config.py               # Env config, postgres:// URL normalization
│   ├── models.py               # Relational models and DB-to-engine adapter
│   ├── services.py             # Persistence, issue diffing, CSV export, matrices
│   ├── routes.py               # Views, JSON APIs, admin CRUD, demo reset
│   ├── templates/              # Jinja2 templates
│   └── static/                 # CSS and client JS
├── tests/                      # Pytest suite (unit and HTTP integration tests)
├── seed.py                     # Seed script (idempotent, --reset option)
├── demo_scenarios.py           # Scripted walkthrough of the demo scenarios
├── render.yaml                 # Render Blueprint (web service + free PostgreSQL)
├── Procfile                    # Gunicorn start command
└── runtime.txt                 # Pinned Python version
```

**How it was built:** I designed the problem breakdown, constraints and test scenarios, and used an AI coding assistant to implement them. I reviewed the results, tested them by hand, and found and fixed issues along the way (for example, an employee being scheduled for 7 consecutive working days, which broke our own 6-day rule).

---

## Local Setup & Run Instructions

### Windows (PowerShell)

```powershell
git clone https://github.com/Luckysha3/smart-roster.git
cd smart-roster
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
Copy-Item .env.example .env
python seed.py --reset
python run.py
```

If PowerShell blocks the activation script, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` first.

For production-style serving on Windows (gunicorn needs Unix):

```powershell
waitress-serve --host=127.0.0.1 --port=5000 --call app:create_app
```

### macOS / Linux

```bash
git clone https://github.com/Luckysha3/smart-roster.git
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

### Environment variables

See `.env.example`. `SECRET_KEY` and `DATABASE_URL` are read from the environment. If `DATABASE_URL` is not set, the app uses a local SQLite file.

---

## Running Tests & Demo Script

Run the full test suite:

```bash
python -m pytest -v
```

Run the scripted demo scenarios against an isolated in-memory database:

```bash
python demo_scenarios.py
```

---

## Deployment

The app is deployed on Render using the Blueprint in `render.yaml` (one web service and one free PostgreSQL database). Tables and sample data are created automatically on first start. Auto-deploy is off, so after pushing new code I redeploy manually from the Render dashboard.

---

## Assumptions

1. **Daily shift model:** Each (employee, date) cell holds one status: `WORKING`, `WEEKLY_OFF`, `HOLIDAY_OFF`, `LEAVE`, or `COMP_OFF`. Intraday shift windows are not modelled.
2. **Weekly offs and ISO weeks:** Weeks run Monday to Sunday. Full weeks (6 or more days in the month, unless fully excused by leave, holiday or comp-off) receive `weekly_off_count` offs (default 1). Partial weeks receive none unless one is needed to avoid exceeding the consecutive-days limit.
3. **Max 6 consecutive working days:** Set by `RuleConfig.max_consecutive_working_days = 6`. Leave, holiday off, comp-off and weekly off all break a streak. Across months, the engine looks back at trailing working days in the previous month's roster, and starts at 0 if none exists.
4. **Operating calendars:** `required_coverage(process, date, holidays)` returns 0 when the process is closed. `ALL_EXCEPT_HOLIDAYS` is closed on company-wide holidays; `EXCEPT_SUNDAYS_AND_HOLIDAYS` is closed on Sundays and company-wide holidays; `ALL_365` is always open. When open, the requirement comes from `min_staff_overrides` (date, then weekday) and falls back to `min_staff_default`.
5. **Holiday work and comp-offs:** Employees default to `HOLIDAY_OFF` on company-wide holidays unless assigned to an operating `ALL_365` process. Working a holiday on an `ALL_365` process earns a `CompOff` record.
6. **Concurrent load limits:** A working employee counts toward all their operating processes that day, subject to `max_processes_per_day = 4`, `max_brands_per_day = 2`, and combined `allocation_pct` of at most 100%.
7. **Backup ranking:** `suggest_backups()` excludes employees on approved leave or comp-off. It ranks candidates by: (1) creates no new errors, (2) net error reduction, (3) same pod, (4) already assigned to the same brand, (5) same process skill, (6) already working versus on weekly off (a displaced weekly off is moved within the same week), and (7) lowest daily workload.
8. **Public holidays:** Holidays are company-wide and configurable in Admin & Rules.
9. **No authentication:** The app has no login. Anyone with the link can use it, including the reset button. This is a deliberate simplification for the assessment.

---

## Demo Scenarios Walkthrough

Start from a clean state with **Admin & Rules, Danger zone, Reset demo data**.

1. **Aarav Nutrition, the case that weekly-off placement alone cannot solve:** `Aarav Nutrition` has one assigned employee (`Vikram Deshmukh`) on an `ALL_365` CS process. Because Vikram needs a weekly off each week, Sundays Dec 6, 13, 20 and 27 appear as 4 Coverage Gap cards (0 of 1 required). The generator reports them honestly instead of producing a fake valid roster. Using **Suggest Backups** and applying a free employee clears them, which shows the human-in-the-loop flow.
2. **Nikhil Kapoor / AuraFit approved leave:** `Nikhil Kapoor` is on approved leave Dec 22-23 and is the only person on `AuraFit ACC`. Those two days show as Coverage Gap cards. Click **Suggest Backups**, pick a candidate with no new gaps, and click **Apply**. The card clears and the diff banner shows the change.
3. **VelvetCare, a multi-employee brand:** `VelvetCare CS` (`ALL_365`, minimum 2) is shared by three employees. Even with `Priya Iyer` on approved leave Dec 9-10, the other two keep Brand Coverage green (2/2).
4. **Riya Sharma / Zest leave:** In **Admin & Rules, Leaves**, Riya's leave on 2026-12-15 is pending. Click **Approve**, go to **Company**, click **Regenerate Unlocked**, filter issues by brand `Zest`, and a new gap appears because Riya is Zest's only employee. Click **Suggest Backups**, review the ranked candidates and their impact preview, and click **Apply** to clear it.
5. **Cell edit and lock:** Click any `W` or `WO` cell in the Company view, change its status with **Lock cell** ticked, and click **Save & Re-validate** to see the before/after issue diff. Then click **Regenerate Unlocked** and confirm the locked cell stays unchanged.

---

## Known Limitations

- No authentication or roles; everyone sees and can change everything.
- Backup assignments applied from suggestions are permanent assignments, not time-bounded ones.
- Regenerating a month looks back at the previous month's roster but does not look ahead into the next month.
- The free hosting tier sleeps when idle, so the first request can be slow.

---

## Tell Us How You Think

### 1. How did you model employees, brands, processes, pods, and their relationships?
`Pod` groups `Employee` records and has a nullable `lead_employee_id` (a deferred foreign key, so the circular reference works on both SQLite and PostgreSQL). `Brand` owns `Process` rows, and each process carries its own `calendar_type`, `min_staff_default` and `min_staff_overrides`. `Assignment` is a many-to-many link between `Employee` and `Process` with an optional `allocation_pct`. This lets one brand have a single owner, two or three employees on different processes, or several people sharing one process, and lets one employee cover several brands, all without code changes.

I chose this because the real structure is uneven: about 80% of brands have one person and the rest are mixed. A flat spreadsheet-style table would force special cases. The trade-off is more joins and a bit more complexity, and an employee's workload has to be computed from assignments instead of read from a single column.

### 2. How does your system generate a roster and determine whether it satisfies the constraints?
`generate_roster()` first keeps any locked cells, then fills in the fixed items: approved leaves, comp-offs and holiday offs. It computes required coverage for every (process, date) from the operating calendar, then orders employees most-constrained first (sole brand owners). For each employee, a month-wide Dynamic Programming pass picks the weekly-off days that keep them within 6 consecutive working days while protecting coverage and honouring preferences where possible. A refinement pass then adjusts shared processes.

The result is then checked by `validate()`, a separate function that re-examines coverage, leaves and comp-offs, holiday comp-off entitlements, daily overload, consecutive streaks, weekly-off counts and preferences. The generator proposes and the validator judges, so a bug in the generator cannot mark its own work as valid. The same validator also checks manual edits and backup suggestions, so there is one source of truth. The roster is only treated as feasible when no `ERROR` issue exists.

### 3. How did you handle single-resource brands versus brands with multiple employees?
For a single-resource brand, every weekly off or leave of that one person is a potential coverage gap, so these employees are scheduled first and their weekly offs are placed on days the brand is closed where possible (for example Sundays for a "no Sundays" brand). When the brand runs 365 days, a gap is unavoidable, and the app reports it and offers backups from the pod instead of hiding it.

For multi-employee brands, offs can be staggered across the assignees, and a planned leave is absorbed whenever the number of assignees exceeds the minimum staff. The check is whether the remaining people still meet each process's requirement, which the Brand view shows as actual versus required per day.

My advice to an operations manager would be to treat any single-owner brand on a 365-day calendar as a known risk, and to pre-assign a named backup from the same pod.

### 4. What happens when an employee manages all processes for a brand but is unavailable on a required day?
The generator respects the leave or weekly off and never quietly pushes the person into work. The validator then raises `NO_COVERAGE`, `SINGLE_POINT_OF_FAILURE` and `LEAVE_VS_COVERAGE` for that day, and `group_issues()` merges them into one Coverage Gap card that states the cause (for example, "Weekly off of Vikram Deshmukh" or "Approved leave of Nikhil Kapoor").

The manager then clicks **Suggest Backups**. The app lists free employees, ranked so that candidates who create no new gap come first, then same pod, same brand and same process skill. Each candidate shows an impact preview. The manager applies one, and the app re-validates and shows a before/after diff. If nobody is free, the gap stays visible as an error and needs a human decision, such as moving a weekly off or arranging cross-training.

### 5. How does your system handle conflicting requirements or insufficient staffing?
Mandatory constraints (coverage, approved leave, the 6-day limit) always beat preferences such as a preferred weekly-off day. Preference misses are shown as warnings, not errors, with the note "keep as-is if required for mandatory coverage". If requirements cannot all be met, the roster is marked infeasible and every problem is listed with an explanation. It is never silently marked valid. When the 6-day limit genuinely cannot be kept without breaking coverage, the error stays visible with the reason.

One lesson from testing: a single real gap used to appear as three separate error rows, which made the dashboard look worse than it was. Grouping them by (brand, process, date) turned 16 raw signals into 6 distinct gaps in the sample data, while keeping every raw signal available.

### 6. Which parts did you automate, and which did you leave under human control? Why?
Automated: calendar and coverage calculations, placing leaves and holidays, weekly-off placement within the streak limit, comp-off grants for holiday work, constraint checking, and simulating the effect of a backup. People are poor at tracking cross-week and cross-brand effects across 35 or more employees, so the computer does this.

Human-controlled: approving leave, choosing which backup steps in, overriding or locking cells, regenerating and publishing. These decisions involve people's lives and client commitments that are not in the database, so the tool suggests and explains but a person decides. Locked cells survive regeneration so manual decisions are not overwritten.

### 7. If the company doubled its team and brand count, what would you change?
At about 70 employees and 28 brands, I expect the engine to remain workable, but I have not benchmarked it, so I would measure first. The changes I would make are:
- re-validate only the affected employee and brands after a single-cell edit, instead of the whole roster;
- add database indexes on employee, process and date;
- paginate and group the Company grid by pod, and add stronger filters;
- run full-company rebuilds as a background job;
- add login and roles so each pod lead sees and approves their own pod.

### 8. If you had one more week, what would you improve first?
First, time-bounded backup assignments, with a start and end date, so a temporary cover does not become a permanent assignment. Second, an optional solver (such as OR-Tools CP-SAT) behind the same `engine/` interface for better global results across pods. Third, look-ahead into the next month when regenerating, plus the approval workflow and notifications for pod leads. I would also add automated tests for more edge cases in holiday and comp-off handling.