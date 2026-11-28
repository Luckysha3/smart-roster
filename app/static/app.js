const STATUS_SHORT = {
  WORKING: "W",
  WEEKLY_OFF: "WO",
  HOLIDAY_OFF: "HO",
  LEAVE: "LV",
  COMP_OFF: "CO",
};

const GAP_TYPES = new Set([
  "NO_COVERAGE",
  "UNDER_STAFFED",
  "LEAVE_VS_COVERAGE",
  "SINGLE_POINT_OF_FAILURE",
]);

function escapeHtml(str) {
  if (str == null) return "";
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function showDiffBanner(title, diff) {
  const banner = document.getElementById("diff-banner");
  if (!banner || !diff) return;
  const resolved = diff.resolved || [];
  const introduced = diff.introduced || [];
  const brands = diff.affected_brands || [];

  let html = `<div style="display:flex;justify-content:space-between;align-items:center;">
    <strong>${escapeHtml(title)}</strong>
    <button class="btn btn-sm" onclick="this.closest('#diff-banner').classList.add('hidden')">Dismiss</button>
  </div>`;
  html += `<div style="margin-top:6px;font-size:13px;">
    Errors: <strong>${diff.errors_before} &rarr; ${diff.errors_after}</strong> |
    Warnings: <strong>${diff.warnings_before} &rarr; ${diff.warnings_after}</strong>
    ${brands.length ? ` | Affected brands: <strong>${escapeHtml(brands.join(", "))}</strong>` : ""}
  </div>`;

  if (resolved.length) {
    html += `<div style="margin-top:6px;color:#065f46;font-size:12px;"><strong>Resolved (${resolved.length}):</strong> ${resolved.slice(0, 4).map(i => escapeHtml(i.message)).join(" • ")}${resolved.length > 4 ? ` (+${resolved.length - 4} more)` : ""}</div>`;
  }
  if (introduced.length) {
    html += `<div style="margin-top:4px;color:#991b1b;font-size:12px;"><strong>Newly Introduced (${introduced.length}):</strong> ${introduced.slice(0, 4).map(i => escapeHtml(i.message)).join(" • ")}${introduced.length > 4 ? ` (+${introduced.length - 4} more)` : ""}</div>`;
  }
  banner.innerHTML = html;
  banner.classList.remove("hidden");
}

// Check sessionStorage for persisted diff across page reload
document.addEventListener("DOMContentLoaded", () => {
  const saved = sessionStorage.getItem("rosterDiffBanner");
  if (saved) {
    sessionStorage.removeItem("rosterDiffBanner");
    try {
      const payload = JSON.parse(saved);
      showDiffBanner(payload.title, payload.diff);
    } catch (_) {}
  }
  bindIssuesFilters();
});

function changeMonth(monthVal) {
  if (!monthVal) return;
  const url = new URL(window.location.href);
  url.searchParams.set("month", monthVal);
  window.location.href = url.toString();
}

async function generateRoster(month, preserveLocked) {
  const btnLabel = preserveLocked ? "Regenerating unlocked cells..." : "Rebuilding entire month...";
  const res = await fetch("/api/roster/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ month, preserve_locked: preserveLocked }),
  });
  const data = await res.json();
  if (!res.ok) {
    alert(data.error || "Generation failed.");
    return;
  }
  if (data.diff) {
    sessionStorage.setItem(
      "rosterDiffBanner",
      JSON.stringify({ title: btnLabel + " complete", diff: data.diff })
    );
  }
  window.location.reload();
}

async function togglePublish(month, currentStatus) {
  const action = currentStatus === "published" ? "unpublish" : "publish";
  let res = await fetch("/api/roster/publish", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ month, action }),
  });
  let data = await res.json();
  if (res.status === 409) {
    if (confirm(`${data.error}\n\nPublish anyway?`)) {
      res = await fetch("/api/roster/publish", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ month, action, force: true }),
      });
      data = await res.json();
    } else {
      return;
    }
  }
  if (!res.ok) {
    alert(data.error || "Failed to update version status.");
    return;
  }
  window.location.reload();
}

// Cell Editor Modal
function openCellModal(td) {
  const modal = document.getElementById("cell-modal");
  if (!modal) return;
  document.getElementById("cell-emp-id").value = td.dataset.empId;
  document.getElementById("cell-date").value = td.dataset.date;
  document.getElementById("cell-emp-name").textContent = td.dataset.empName;
  document.getElementById("cell-date-label").textContent = td.dataset.dateLabel || td.dataset.date;
  document.getElementById("cell-processes").textContent = td.dataset.processes || "None (Floater / Pool)";
  document.getElementById("cell-status").value = td.dataset.status || "WORKING";
  document.getElementById("cell-locked").checked = td.dataset.locked === "true";
  modal.classList.remove("hidden");
}

function closeCellModal() {
  document.getElementById("cell-modal")?.classList.add("hidden");
}

async function saveCellEdit(month) {
  const empId = Number(document.getElementById("cell-emp-id").value);
  const dateStr = document.getElementById("cell-date").value;
  const status = document.getElementById("cell-status").value;
  const locked = document.getElementById("cell-locked").checked;

  const res = await fetch("/api/roster/cell", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ month, employee_id: empId, date: dateStr, status, locked }),
  });
  const data = await res.json();
  if (!res.ok) {
    alert(data.error || "Failed to update cell.");
    return;
  }

  closeCellModal();
  updateCellInDOM(empId, dateStr, data.entry.status, data.entry.locked);
  renderIssuesList(data.grouped_issues || data.issues || [], month);
  showDiffBanner("Cell Edit & Re-validation", data.diff);
}

function updateCellInDOM(empId, dateStr, status, locked) {
  const td = document.querySelector(`.roster-cell[data-emp-id="${empId}"][data-date="${dateStr}"]`);
  if (!td) return;
  td.dataset.status = status;
  td.dataset.locked = locked ? "true" : "false";
  td.className = `roster-cell st-${status}` + (locked ? " cell-locked" : "");
  td.textContent = STATUS_SHORT[status] || status;

  const row = td.closest("tr");
  if (row) {
    const cells = row.querySelectorAll(".roster-cell");
    let wCount = 0;
    let woCount = 0;
    cells.forEach(c => {
      if (c.dataset.status === "WORKING") wCount += 1;
      if (c.dataset.status === "WEEKLY_OFF") woCount += 1;
    });
    const wTot = row.querySelector(".emp-total-w");
    const woTot = row.querySelector(".emp-total-wo");
    if (wTot) wTot.textContent = String(wCount);
    if (woTot) woTot.textContent = String(woCount);
  }
}

function jumpToCell(empId, dateStr) {
  if (!empId || !dateStr) return;
  const td = document.querySelector(`.roster-cell[data-emp-id="${empId}"][data-date="${dateStr}"]`);
  if (td) {
    td.scrollIntoView({ behavior: "smooth", block: "center", inline: "center" });
    td.classList.add("cell-flash");
    setTimeout(() => td.classList.remove("cell-flash"), 2000);
    openCellModal(td);
  } else {
    alert("This cell is not visible in the current filtered view. Switch to Company View to edit it.");
  }
}

// Issues rendering & filtering
function renderIssuesList(groupedIssues, month) {
  window.CURRENT_ISSUES = groupedIssues;
  const errKpi = document.getElementById("kpi-errors");
  const rawErrKpi = document.getElementById("kpi-raw-errors");
  const warnKpi = document.getElementById("kpi-warnings");

  const errCount = groupedIssues.filter(g => g.severity === "ERROR").length;
  let rawErrCount = 0;
  let warnCount = 0;
  groupedIssues.forEach(g => {
    const inner = g.issues || [g];
    inner.forEach(i => {
      if (i.severity === "ERROR") rawErrCount += 1;
      if (i.severity === "WARNING") warnCount += 1;
    });
  });

  if (errKpi) errKpi.textContent = errCount;
  if (rawErrKpi) {
    rawErrKpi.textContent = rawErrCount !== errCount ? `(${rawErrCount} raw)` : "";
  }
  if (warnKpi) warnKpi.textContent = warnCount;

  // Update error highlight rings on grid cells across all underlying issues
  document.querySelectorAll(".roster-cell.cell-has-error").forEach(el => el.classList.remove("cell-has-error"));
  groupedIssues.forEach(g => {
    const inner = g.issues || [g];
    inner.forEach(i => {
      if (i.severity === "ERROR" && i.employee_id && i.date) {
        const td = document.querySelector(`.roster-cell[data-emp-id="${i.employee_id}"][data-date="${i.date}"]`);
        if (td) td.classList.add("cell-has-error");
      }
    });
  });

  applyIssuesFilters(month);
}

function bindIssuesFilters() {
  const sev = document.getElementById("filter-severity");
  const brand = document.getElementById("filter-brand");
  const dt = document.getElementById("filter-date");
  if (!sev) return;
  const month = sev.dataset.month;
  [sev, brand, dt].forEach(el => {
    if (el) el.addEventListener("change", () => applyIssuesFilters(month));
  });
}

function applyIssuesFilters(month) {
  const container = document.getElementById("issues-list");
  if (!container) return;
  const items = window.CURRENT_ISSUES || [];
  const sevFilter = document.getElementById("filter-severity")?.value || "ALL";
  const brandFilter = document.getElementById("filter-brand")?.value || "ALL";
  const dateFilter = document.getElementById("filter-date")?.value || "";

  const filtered = items.filter(g => {
    if (sevFilter !== "ALL" && g.severity !== sevFilter) return false;
    if (brandFilter !== "ALL" && (g.brand || "") !== brandFilter) return false;
    if (dateFilter && g.date !== dateFilter) return false;
    return true;
  });

  const countLabel = document.getElementById("issues-filtered-count");
  if (countLabel) countLabel.textContent = `${filtered.length} shown`;

  if (!filtered.length) {
    container.innerHTML = `<div style="padding:16px;color:#065f46;background:#ecfdf3;border-radius:6px;">No matching issues found.</div>`;
    return;
  }

  container.innerHTML = filtered.map(g => {
    const isGap = Boolean(g.is_coverage_gap);
    const canBackup = isGap && g.process_id && g.date;
    const canJump = g.employee_id && g.date;
    const causes = g.causes || [];
    const badgeLabel = isGap ? "COVERAGE GAP" : g.type;
    const signalCount = g.raw_count && g.raw_count > 1 ? `<span style="font-size:11px;color:#64748b;">(${g.raw_count} signals)</span>` : "";

    return `<div class="issue-card sev-${escapeHtml(g.severity)}">
      <div style="flex:1;min-width:240px;">
        <div class="issue-meta">
          <span class="badge badge-${g.severity === "ERROR" ? "error" : (g.severity === "WARNING" ? "warning" : "info")}">${escapeHtml(g.severity)}</span>
          <span class="badge" style="background:${isGap ? "#fee2e2;color:#991b1b" : "#e2e8f0;color:#1e293b"};">${escapeHtml(badgeLabel)}</span>
          ${g.brand ? `<span class="badge" style="background:#dbeafe;color:#1e40af;">${escapeHtml(g.brand)}${g.process ? " · " + escapeHtml(g.process) : ""}</span>` : ""}
          ${g.date ? `<span style="font-size:12px;color:#64748b;">${escapeHtml(g.date)}</span>` : ""}
          ${signalCount}
        </div>
        <div class="issue-msg">${escapeHtml(g.summary || g.message)}</div>
        ${causes.length ? `<ul class="issue-causes">${causes.map(c => `<li>${escapeHtml(c)}</li>`).join("")}</ul>` : ""}
        <div class="issue-fix">Suggested fix: ${escapeHtml(g.suggested_fix)}</div>
      </div>
      <div class="issue-actions">
        ${canJump ? `<button class="btn btn-sm" onclick="jumpToCell(${g.employee_id}, '${escapeHtml(g.date)}')">Jump to Cell</button>` : ""}
        ${canBackup ? `<button class="btn btn-sm btn-primary" onclick="openBackupModal('${escapeHtml(month)}', '${escapeHtml(g.date)}', ${g.process_id}, '${escapeHtml((g.brand || "") + " · " + (g.process || ""))}')">Suggest Backups</button>` : ""}
      </div>
    </div>`;
  }).join("");
}

// Backup Suggestions Modal
async function openBackupModal(month, dateStr, processId, label) {
  const modal = document.getElementById("backup-modal");
  const body = document.getElementById("backup-modal-body");
  const title = document.getElementById("backup-modal-title");
  if (!modal || !body) return;

  title.textContent = `Backup Candidates for ${label} on ${dateStr}`;
  body.innerHTML = "<p>Evaluating candidates and simulating validator impact...</p>";
  modal.classList.remove("hidden");

  const res = await fetch(
    `/api/backups?month=${encodeURIComponent(month)}&date=${encodeURIComponent(dateStr)}&process_id=${encodeURIComponent(processId)}`
  );
  const data = await res.json();
  if (!res.ok) {
    body.innerHTML = `<p style="color:#dc2626;">${escapeHtml(data.error || "Failed to load backups.")}</p>`;
    return;
  }
  const cands = data.candidates || [];
  if (!cands.length) {
    body.innerHTML = "<p>No eligible backup employees found for this date.</p>";
    return;
  }

  body.innerHTML = `<table class="data-table">
    <thead>
      <tr>
        <th>Candidate</th>
        <th>Match</th>
        <th>Load</th>
        <th>Impact Preview</th>
        <th></th>
      </tr>
    </thead>
    <tbody>
      ${cands.map(c => `<tr>
        <td><strong>${escapeHtml(c.employee_name)}</strong><br><span style="font-size:11px;color:#64748b;">${escapeHtml(c.pod_name)} · Status: ${escapeHtml(c.current_status)}</span></td>
        <td>
          ${c.same_pod ? '<span class="badge badge-published">Same Pod</span> ' : '<span class="badge badge-info">Other Pod</span> '}
          ${c.same_brand ? '<span class="badge badge-lead">Same Brand</span> ' : ""}
          ${c.same_skill ? '<span class="badge" style="background:#f3e8ff;color:#6b21a8;">Same Skill</span>' : ""}
        </td>
        <td>${c.current_brands_count} brand(s)<br>${c.current_processes_count} proc(s)</td>
        <td style="color:${c.creates_new_gap ? "#991b1b" : "#065f46"};font-weight:500;">${escapeHtml(c.impact_summary)}</td>
        <td><button class="btn btn-sm btn-success" onclick="applyBackup('${escapeHtml(month)}', ${c.employee_id}, ${processId}, '${escapeHtml(dateStr)}')">Apply</button></td>
      </tr>`).join("")}
    </tbody>
  </table>`;
}

function closeBackupModal() {
  document.getElementById("backup-modal")?.classList.add("hidden");
}

async function applyBackup(month, employeeId, processId, dateStr) {
  const res = await fetch("/api/backups/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ month, employee_id: employeeId, process_id: processId, date: dateStr }),
  });
  const data = await res.json();
  if (!res.ok) {
    alert(data.error || "Failed to apply backup.");
    return;
  }
  closeBackupModal();
  if (data.diff) {
    sessionStorage.setItem(
      "rosterDiffBanner",
      JSON.stringify({ title: "Backup Applied & Roster Re-validated", diff: data.diff })
    );
  }
  window.location.reload();
}
