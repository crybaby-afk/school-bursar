let csrf = "";
let permissions = new Set();
let students = [];
let expenseEntries = [];
const $ = id => document.getElementById(id);

function formatKsh(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) return String(value ?? "");
  return `KSh ${new Intl.NumberFormat("en-KE", {
    minimumFractionDigits: 2, maximumFractionDigits: 2
  }).format(amount)}`;
}

async function api(path, method = "GET", data) {
  const headers = {"X-CSRF-Token": csrf};
  if (data !== undefined) headers["Content-Type"] = "application/json";
  const r = await fetch("/api" + path, {method, credentials: "same-origin", headers,
    body: data === undefined ? undefined : JSON.stringify(data)});
  const raw = await r.text();
  let result = {};
  if (raw) {
    try { result = JSON.parse(raw); }
    catch { result = {error: raw}; }
  }
  if (!r.ok) {
    const error = new Error(result.error || `Request failed (${r.status})`);
    error.status = r.status;
    throw error;
  }
  return result;
}

function notice(id, message = "", isError = false) {
  const el = $(id);
  el.textContent = message;
  el.classList.toggle("error", isError);
}

function addCell(row, value) {
  const cell = row.insertCell();
  cell.textContent = value == null ? "" : String(value);
  return cell;
}

function fill(table, headings, rows) {
  table.replaceChildren();
  const head = table.createTHead().insertRow();
  headings.forEach(label => {
    const th = document.createElement("th");
    th.scope = "col";
    th.textContent = label;
    head.appendChild(th);
  });
  const body = table.createTBody();
  rows.forEach(values => {
    const row = body.insertRow();
    values.forEach(value => addCell(row, value));
  });
}

function can(permission) {
  return permissions.has(permission);
}

function showView(name) {
  document.querySelectorAll("[id^='view-']").forEach(view => view.classList.add("hidden"));
  $(`view-${name}`).classList.remove("hidden");
  document.querySelectorAll("nav [data-view]").forEach(button => {
    button.setAttribute("aria-current", String(button.dataset.view === name));
  });
}

function applyPermissions() {
  const visible = {
    dashboard: can("report.read"),
    students: can("student.read"),
    fees: can("fee.write"),
    payments: can("payment.write"),
    expenses: can("report.read") || can("expense.write") || can("expense.approve") || can("expense.pay"),
    reports: can("report.read")
  };
  document.querySelectorAll("nav [data-view]").forEach(button => {
    button.classList.toggle("hidden", !visible[button.dataset.view]);
  });
  $("student-create-card").classList.toggle("hidden", !can("student.write"));
  $("invoice-form").closest(".card").classList.toggle("hidden", !can("fee.write"));
  $("bulk-invoice-form").closest(".card").classList.toggle("hidden", !can("fee.write"));
  $("expense-create-card").classList.toggle("hidden", !can("expense.write"));
  $("download-arrears").classList.toggle("hidden", !can("report.read"));
  $("load-audit").classList.toggle("hidden", !can("audit.read"));
}

async function activate(data) {
  csrf = data.csrf;
  permissions = new Set(data.permissions);
  $("who").textContent = `${data.username} (${data.role})`;
  $("login").classList.add("hidden");
  $("app").classList.remove("hidden");
  $("logout").classList.remove("hidden");
  applyPermissions();
  const firstView = can("report.read") ? "dashboard" : "students";
  showView(firstView);
  if (can("report.read")) await loadDashboard();
  if (can("student.read")) {
    await searchStudents();
    if (!$("allocations").children.length) addAllocationRow();
  }
  if (can("report.read") || can("expense.write") || can("expense.approve") || can("expense.pay")) {
    await loadExpenses();
  }
}

async function loadDashboard() {
  try {
    const data = await api("/reports/dashboard");
    $("dash").replaceChildren();
    $("dash").classList.add("metric-grid");
    [["Billed", data.billed], ["Collected", data.collected], ["Receivables", data.receivables],
      ["Expenditure", data.expenditure], ["Cash available", data.cash_available], ["Students", data.students]]
      .forEach(([label, value]) => {
        const metric = document.createElement("span");
        metric.className = "metric-card";
        const title = document.createElement("span");
        title.className = "metric-label";
        title.textContent = label;
        const amount = document.createElement("b");
        amount.textContent = label === "Students" ? Number(value).toLocaleString("en-KE") : formatKsh(value);
        metric.append(title, amount);
        $("dash").appendChild(metric);
      });
    notice("dashboard-message");
  } catch (error) {
    notice("dashboard-message", error.message, true);
  }
}

async function searchStudents() {
  try {
    const query = encodeURIComponent($("q").value.trim());
    students = await api(`/students?q=${query}`);
    const table = $("st");
    table.replaceChildren();
    const head = table.createTHead().insertRow();
    ["ID", "Admission", "Name", "Class", "Guardian", "Balance", "Actions"].forEach(label => {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = label;
      head.appendChild(th);
    });
    const body = table.createTBody();
    students.forEach(student => {
      const row = body.insertRow();
      [student.id, student.adm_no, student.name, `${student.section} ${student.grade}`,
        [student.guardian_name, student.guardian_phone].filter(Boolean).join(" · "), formatKsh(student.balance)]
        .forEach(value => addCell(row, value));
      const actions = row.insertCell();
      actions.className = "actions";
      addButton(actions, "Statement", () => loadStatement(student), "secondary");
      if (can("student.write")) {
        addButton(actions, "Edit", () => editStudent(student), "secondary");
        addButton(actions, "Deactivate", () => deactivateStudent(student), "danger");
      }
    });
    notice("student-message", `${students.length} student${students.length === 1 ? "" : "s"} found.`);
    refreshAllocationOptions();
  } catch (error) {
    notice("student-message", error.message, true);
  }
}

function addButton(container, label, action, className = "") {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  if (className) button.className = className;
  button.addEventListener("click", action);
  container.appendChild(button);
  return button;
}

async function loadStatement(student) {
  $("statement-card").classList.remove("hidden");
  $("statement-name").textContent = `${student.name} (${student.adm_no})`;
  try {
    const data = await api(`/students/${student.id}/statement`);
    fill($("statement-table"), ["Date", "Type", "Description", "Amount (KSh)", "Running balance"],
      data.lines.map(line => [new Date(line.date).toLocaleString(), line.type, line.description,
        formatKsh(line.amount), formatKsh(line.running)]));
    notice("statement-message");
  } catch (error) {
    notice("statement-message", error.message, true);
  }
}

function editStudent(student) {
  const form = $("student-edit-form");
  for (const field of ["adm_no", "name", "section", "grade", "guardian_name", "guardian_phone"]) {
    form.elements[field].value = student[field] || "";
  }
  $("editing-admission").textContent = student.adm_no;
  $("student-edit-card").dataset.studentId = student.id;
  $("student-edit-card").classList.remove("hidden");
  notice("student-edit-message");
  $("student-edit-card").scrollIntoView({behavior: "smooth", block: "start"});
}

async function deactivateStudent(student) {
  if (!window.confirm(`Deactivate ${student.name} (${student.adm_no})? They will no longer appear in active student searches.`)) return;
  try {
    await api(`/students/${student.id}/deactivate`, "POST", {});
    await searchStudents();
    notice("student-message", `${student.name} was deactivated.`);
  } catch (error) {
    notice("student-message", error.message, true);
  }
}

function refreshAllocationOptions() {
  document.querySelectorAll(".allocation-student").forEach(select => {
    const selected = select.value;
    select.replaceChildren();
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Select student";
    select.appendChild(placeholder);
    students.forEach(student => {
      const option = document.createElement("option");
      option.value = student.id;
      option.textContent = `${student.adm_no} — ${student.name}`;
      select.appendChild(option);
    });
    select.value = selected;
  });
}

function updateAllocationSummary() {
  const total = Math.max(Number($("payment-form").elements.amount.value) || 0, 0);
  const allocated = Array.from(document.querySelectorAll("#allocations .allocation-amount"))
    .reduce((sum, input) => sum + (Number(input.value) || 0), 0);
  const progress = $("allocation-progress");
  const summary = $("allocation-summary");
  progress.max = Math.max(total, 0.01);
  progress.value = Math.min(allocated, total);
  summary.classList.remove("error");
  if (allocated > total + 0.005) {
    summary.textContent = `Overallocated by ${formatKsh(allocated - total)}.`;
    summary.classList.add("error");
  } else if (total > 0 && Math.abs(allocated - total) < 0.005) {
    summary.textContent = `Allocation matches payment total: ${formatKsh(total)}.`;
  } else {
    summary.textContent = `Allocated ${formatKsh(allocated)} of ${formatKsh(total)} · ${formatKsh(Math.max(total - allocated, 0))} remaining.`;
  }
}

function addAllocationRow() {
  if ($("allocations").children.length >= 20) {
    notice("payment-message", "A payment can be allocated to at most 20 students.", true);
    return;
  }
  const row = document.createElement("div");
  row.className = "alloc-row";
  const student = document.createElement("select");
  student.className = "allocation-student";
  student.required = true;
  student.setAttribute("aria-label", "Student receiving this allocation");
  const amount = document.createElement("input");
  amount.className = "allocation-amount";
  amount.type = "number";
  amount.min = "0.01";
  amount.step = "0.01";
  amount.placeholder = "Allocation (KSh)";
  amount.required = true;
  amount.setAttribute("aria-label", "Allocation amount in KSh");
  const remove = addButton(row, "Remove", () => {
    row.remove();
    if (!$("allocations").children.length) addAllocationRow();
    updateAllocationSummary();
  }, "danger");
  remove.setAttribute("aria-label", "Remove allocation");
  row.prepend(amount);
  row.prepend(student);
  $("allocations").appendChild(row);
  refreshAllocationOptions();
  row.addEventListener("input", updateAllocationSummary);
  row.addEventListener("change", updateAllocationSummary);
  updateAllocationSummary();
}

function renderExpenses() {
  const counts = {pending: 0, approved: 0, paid: 0, rejected: 0};
  expenseEntries.forEach(expense => {
    if (Object.hasOwn(counts, expense.status)) counts[expense.status] += 1;
  });
  const summary = $("expense-summary");
  summary.replaceChildren();
  [
    ["Awaiting approval", counts.pending, "pending"],
    ["Ready to pay", counts.approved, ""],
    ["Paid", counts.paid, ""],
    ["All expenses", expenseEntries.length, ""]
  ].forEach(([label, count, className]) => {
    const stat = document.createElement("div");
    stat.className = `queue-stat ${className}`.trim();
    const title = document.createElement("span");
    title.textContent = label;
    const value = document.createElement("b");
    value.textContent = count;
    stat.append(title, value);
    summary.appendChild(stat);
  });

  const filter = $("expense-status-filter").value;
  const expenses = filter === "all" ? expenseEntries : expenseEntries.filter(item => item.status === filter);
  const table = $("expense-table");
  table.replaceChildren();
  const head = table.createTHead().insertRow();
  ["ID", "Description", "Amount (KSh)", "Category", "Supplier", "Status", "Actions"].forEach(label => {
    const th = document.createElement("th");
    th.scope = "col";
    th.textContent = label;
    head.appendChild(th);
  });
  const body = table.createTBody();
  expenses.forEach(expense => {
    const row = body.insertRow();
    [expense.id, expense.description, formatKsh(expense.amount), expense.category, expense.supplier, expense.status]
      .forEach(value => addCell(row, value));
    const actions = row.insertCell();
    actions.className = "actions";
    if (expense.status === "pending" && can("expense.approve")) {
      addButton(actions, "Approve", () => updateExpense(expense.id, "approve"), "secondary");
      addButton(actions, "Reject", () => updateExpense(expense.id, "reject"), "danger");
    }
    if (expense.status === "approved" && can("expense.pay")) {
      addButton(actions, "Mark paid", () => payExpense(expense.id), "secondary");
    }
  });
  notice("expense-message", `${expenses.length} shown from ${expenseEntries.length} expense record${expenseEntries.length === 1 ? "" : "s"} returned.`);
}

async function loadExpenses() {
  try {
    expenseEntries = await api("/expenses");
    renderExpenses();
  } catch (error) {
    notice("expense-message", error.message, true);
  }
}

async function updateExpense(id, action) {
  try {
    await api(`/expenses/${id}/${action}`, "POST", {});
    await loadExpenses();
  } catch (error) {
    notice("expense-message", error.message, true);
  }
}

async function payExpense(id) {
  try {
    await api(`/expenses/${id}/pay`, "POST", {method: $("expense-method").value});
    await loadExpenses();
    if (can("report.read")) await loadDashboard();
  } catch (error) {
    notice("expense-message", error.message, true);
  }
}

async function loadReport(kind) {
  const table = $("report-table");
  try {
    if (kind === "arrears") {
      const rows = await api("/reports/arrears");
      fill(table, ["Admission", "Name", "Section", "Grade", "Balance (KSh)"],
        rows.map(row => [row.adm_no, row.name, row.section, row.grade, formatKsh(row.balance)]));
    } else if (kind === "collections") {
      const rows = await api("/reports/collections");
      fill(table, ["Section", "Method", "Collected (KSh)"],
        rows.map(row => [row.section, row.method, formatKsh(row.total)]));
    } else if (kind === "trial-balance") {
      const report = await api("/reports/trial-balance");
      fill(table, ["Code", "Account", "Type", "Debits", "Credits", "Balance"],
        report.accounts.map(row => [row.code, row.name, row.type, formatKsh(row.debit), formatKsh(row.credit), formatKsh(row.balance)]));
      notice("report-message", report.balanced ? "Trial balance is balanced." : "Warning: trial balance does not balance.", !report.balanced);
      return;
    } else if (kind === "audit") {
      const rows = await api("/audit");
      fill(table, ["Time", "User", "IP", "Action", "Entity", "ID", "Details"],
        rows.map(row => [row.ts, row.user, row.ip, row.action, row.entity, row.entity_id, row.detail]));
    }
    notice("report-message");
  } catch (error) {
    notice("report-message", error.message, true);
  }
}

document.querySelectorAll("nav [data-view]").forEach(button => {
  button.addEventListener("click", () => {
    showView(button.dataset.view);
    if (button.dataset.view === "dashboard" && can("report.read")) loadDashboard();
    if (button.dataset.view === "expenses") loadExpenses();
    if (button.dataset.view === "students" && can("student.read")) searchStudents();
  });
});

$("login-form").addEventListener("submit", async event => {
  event.preventDefault();
  notice("le");
  try {
    await activate(await api("/login", "POST", {username: $("u").value, password: $("p").value}));
  } catch (error) {
    notice("le", error.message, true);
  }
});

$("logout").addEventListener("click", async () => {
  try {
    await api("/logout", "POST", {});
  } catch (error) {
    notice("dashboard-message", error.message, true);
    return;
  }
  csrf = "";
  permissions.clear();
  $("who").textContent = "";
  $("app").classList.add("hidden");
  $("login").classList.remove("hidden");
  $("logout").classList.add("hidden");
  $("p").value = "";
});

$("search-form").addEventListener("submit", event => {
  event.preventDefault();
  searchStudents();
});

$("student-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = Object.fromEntries(new FormData(form));
  try {
    await api("/students", "POST", data);
    form.reset();
    await searchStudents();
    notice("student-create-message", "Student added.");
  } catch (error) {
    notice("student-create-message", error.message, true);
  }
});

$("student-edit-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const id = $("student-edit-card").dataset.studentId;
  try {
    await api(`/students/${id}`, "PATCH", Object.fromEntries(new FormData(form)));
    $("student-edit-card").classList.add("hidden");
    await searchStudents();
    notice("student-message", "Student details updated.");
  } catch (error) {
    notice("student-edit-message", error.message, true);
  }
});

$("cancel-edit").addEventListener("click", () => $("student-edit-card").classList.add("hidden"));

$("invoice-form").addEventListener("submit", async event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.currentTarget));
  const id = data.student_id;
  delete data.student_id;
  try {
    const result = await api(`/students/${id}/invoices`, "POST", data);
    event.currentTarget.reset();
    notice("invoice-message", `Invoice created. New balance: ${formatKsh(result.balance)}.`);
    if (can("report.read")) await loadDashboard();
  } catch (error) {
    notice("invoice-message", error.message, true);
  }
});

$("bulk-invoice-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  try {
    const result = await api("/invoices/bulk", "POST", Object.fromEntries(new FormData(form)));
    form.reset();
    notice("bulk-invoice-message", `${result.charged} student invoices created.`);
    if (can("report.read")) await loadDashboard();
  } catch (error) {
    notice("bulk-invoice-message", error.message, true);
  }
});

$("add-allocation").addEventListener("click", addAllocationRow);
$("payment-form").addEventListener("input", updateAllocationSummary);
$("payment-form").addEventListener("change", updateAllocationSummary);
$("expense-status-filter").addEventListener("change", renderExpenses);

$("payment-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const formData = Object.fromEntries(new FormData(form));
  const allocations = Array.from(document.querySelectorAll("#allocations .alloc-row"), row => ({
    student_id: Number(row.querySelector(".allocation-student").value),
    amount: row.querySelector(".allocation-amount").value
  }));
  try {
    const result = await api("/payments", "POST", {...formData, allocations});
    notice("payment-message", `Payment recorded. Receipt ${result.receipt_no}. Student credit created: ${formatKsh(result.credit_created)}.`);
    $("receipt-link").replaceChildren();
    const link = document.createElement("a");
    link.href = `/api/payments/${result.id}/receipt`;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = "Open receipt";
    $("receipt-link").appendChild(link);
    $("receipt-link").classList.remove("hidden");
    form.reset();
    $("allocations").replaceChildren();
    addAllocationRow();
    await searchStudents();
    if (can("report.read")) await loadDashboard();
  } catch (error) {
    notice("payment-message", error.message, true);
  }
});

$("expense-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  try {
    await api("/expenses", "POST", Object.fromEntries(new FormData(form)));
    form.reset();
    notice("expense-create-message", "Expense recorded and awaiting approval.");
    await loadExpenses();
  } catch (error) {
    notice("expense-create-message", error.message, true);
  }
});

$("refresh-expenses").addEventListener("click", loadExpenses);
$("refresh-dashboard").addEventListener("click", loadDashboard);
$("load-arrears").addEventListener("click", () => loadReport("arrears"));
$("load-collections").addEventListener("click", () => loadReport("collections"));
$("load-trial-balance").addEventListener("click", () => loadReport("trial-balance"));
$("load-audit").addEventListener("click", () => loadReport("audit"));

api("/session").then(activate).catch(error => {
  if (error.status !== 401) notice("le", error.message, true);
});
