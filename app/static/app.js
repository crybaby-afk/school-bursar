let csrf = "";
const $ = id => document.getElementById(id);
async function api(path, method = "GET", data) {
  const r = await fetch("/api" + path, {method, credentials: "same-origin",
    headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf}, body: data ? JSON.stringify(data) : undefined});
  const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || r.status); return j;
}
function fill(tbl, head, rows) {  // textContent only: no HTML injection
  tbl.replaceChildren(); const h = tbl.insertRow(); head.forEach(t => h.appendChild(Object.assign(document.createElement("th"), {textContent: t})));
  rows.forEach(r => { const tr = tbl.insertRow(); r.forEach(v => tr.insertCell().textContent = v); });
}
async function load() {
  try {
    const d = await api("/reports/dashboard"); $("dash").replaceChildren();
    [["Billed", d.billed], ["Collected", d.collected], ["Outstanding", d.receivables], ["Spent", d.expenditure], ["Cash available", d.cash_available], ["Students", d.students]]
      .forEach(([k, v]) => { const s = document.createElement("span"); s.className = "k"; s.textContent = k; const b = document.createElement("b"); b.textContent = v; s.appendChild(b); $("dash").appendChild(s); });
  } catch (e) {}
  search();
}
async function search() {
  const s = await api("/students?q=" + encodeURIComponent($("q").value));
  fill($("st"), ["ID", "Adm", "Name", "Class", "Balance"], s.map(x => [x.id, x.adm_no, x.name, x.section + " " + x.grade, x.balance]));
}
$("go").onclick = async () => { try {
  const r = await api("/login", "POST", {username: $("u").value, password: $("p").value}); csrf = r.csrf;
  $("who").textContent = r.username + " (" + r.role + ")"; $("login").classList.add("hide"); $("app").classList.remove("hide"); load();
} catch (e) { $("le").textContent = e.message; } };
$("sq").onclick = search;
$("ar").onclick = async () => { const a = await api("/reports/arrears"); fill($("at"), ["Adm", "Name", "Class", "Balance"], a.map(x => [x.adm_no, x.name, x.section + " " + x.grade, x.balance])); };
$("pp").onclick = async () => { try {
  const amt = $("pm").value; const r = await api("/payments", "POST", {method: $("pt").value, reference: $("pr").value, amount: amt, allocations: [{student_id: +$("pa").value, amount: amt}]});
  $("pe").className = ""; $("pe").textContent = "Saved. Receipt " + r.receipt_no; load();
} catch (e) { $("pe").className = "err"; $("pe").textContent = e.message; } };
