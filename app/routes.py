import csv, io, json, re, time, secrets, hmac
from decimal import Decimal, InvalidOperation
from functools import wraps
from flask import Blueprint, request, session, jsonify, g, Response
from markupsafe import escape
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash, check_password_hash
from . import ledger
from .models import (db, User, Student, Invoice, Payment, Allocation, Counter, Expense, AuditLog,
                     METHOD_ACCOUNT, CATEGORY_ACCOUNT)

bp = Blueprint("api", __name__, url_prefix="/api")
MAX_AMOUNT = Decimal("100000000")
SECTIONS = {"primary", "secondary"}
PERMS = {
    "admin": {"user.manage", "student.write", "student.read", "report.read", "audit.read", "expense.approve", "payment.reverse"},
    "bursar": {"student.write", "student.read", "fee.write", "payment.write", "expense.write", "expense.pay", "report.read"},
    "principal": {"student.read", "report.read", "expense.approve", "payment.reverse", "audit.read"},
    "accountant": {"student.read", "report.read", "audit.read"},
}
_fails = {}  # (user, ip) -> (count, locked_until)
_DUMMY = generate_password_hash("dummy-password-for-timing")


class ApiError(Exception):
    def __init__(self, msg, code=400):
        self.msg, self.code = msg, code


@bp.errorhandler(ApiError)
def _api_err(e):
    db.session.rollback()
    return jsonify(error=e.msg), e.code


def dec(v, field="amount"):
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, AttributeError):
        raise ApiError(f"Invalid {field}")
    if not d.is_finite() or d <= 0 or d > MAX_AMOUNT or d != d.quantize(Decimal("0.01")):
        raise ApiError(f"{field} must be a positive amount with at most 2 decimals")
    return d.quantize(Decimal("0.01"))


def text(d, key, maxlen=120, required=True):
    v = d.get(key)
    v = v.strip() if isinstance(v, str) else ""
    if required and not v:
        raise ApiError(f"{key} is required")
    if len(v) > maxlen:
        raise ApiError(f"{key} too long")
    return v or None


def body():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        raise ApiError("JSON object body required")
    return d


def check_password_policy(pw):
    if len(pw) < 10 or not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        raise ApiError("Password needs 10+ characters with letters and digits")


def audit(action, entity=None, entity_id=None, **detail):
    u = getattr(g, "user", None)
    db.session.add(AuditLog(user=u.username if u else detail.pop("user", None), ip=request.remote_addr,
                            action=action, entity=entity, entity_id=entity_id, detail=json.dumps(detail, default=str)))


def need(perm):
    def deco(fn):
        @wraps(fn)
        def wrap(*a, **k):
            uid = session.get("uid")
            u = db.session.get(User, uid) if uid else None
            if not u or not u.active:
                session.clear(); raise ApiError("Authentication required", 401)
            if perm not in PERMS.get(u.role, ()):  # enforced server-side on every call
                raise ApiError("Forbidden", 403)
            if request.method not in ("GET", "HEAD"):
                tok = request.headers.get("X-CSRF-Token", "")
                if not hmac.compare_digest(tok, session.get("csrf", "")):
                    raise ApiError("Invalid CSRF token", 403)
            g.user = u
            return fn(*a, **k)
        return wrap
    return deco


# ---------------- auth & users ----------------
@bp.post("/login")
def login():
    d = body(); name = str(d.get("username", "")).lower()[:64]; key = (name, request.remote_addr)
    cnt, until = _fails.get(key, (0, 0))
    if until > time.time():
        raise ApiError("Too many attempts. Try again later.", 429)
    u = db.session.scalar(select(User).where(User.username == name))
    ok = check_password_hash(u.password_hash if u else _DUMMY, str(d.get("password", ""))) and u and u.active
    if not ok:
        cnt += 1; _fails[key] = (cnt, time.time() + 900 if cnt >= 5 else 0)
        audit("login_failed", user=name); db.session.commit()
        raise ApiError("Invalid credentials", 401)
    _fails.pop(key, None); session.clear(); session.permanent = True
    session["uid"] = u.id; session["csrf"] = secrets.token_urlsafe(32); g.user = u
    audit("login", "user", u.id); db.session.commit()
    return jsonify(username=u.username, role=u.role, csrf=session["csrf"], permissions=sorted(PERMS[u.role]))


@bp.post("/logout")
@need("student.read")
def logout():
    audit("logout"); db.session.commit(); session.clear(); return jsonify(ok=True)


@bp.get("/session")
@need("student.read")
def current_session():
    return jsonify(username=g.user.username, role=g.user.role, csrf=session["csrf"],
                   permissions=sorted(PERMS[g.user.role]))


@bp.post("/users")
@need("user.manage")
def create_user():
    d = body(); role = d.get("role")
    if role not in PERMS: raise ApiError("Unknown role")
    pw = str(d.get("password", "")); check_password_policy(pw)
    u = User(username=text(d, "username", 64).lower(), password_hash=generate_password_hash(pw), role=role)
    db.session.add(u)
    try: db.session.flush()
    except IntegrityError: raise ApiError("Username exists", 409)
    audit("user_create", "user", u.id, role=role); db.session.commit()
    return jsonify(id=u.id), 201


# ---------------- students & fees ----------------
def outstanding(sid):
    charges = db.session.scalar(select(func.coalesce(func.sum(Invoice.amount), 0)).where(Invoice.student_id == sid))
    paid = db.session.scalar(select(func.coalesce(func.sum(Allocation.amount), 0)).join(Payment)
                             .where(Allocation.student_id == sid, Payment.status == "confirmed"))
    return Decimal(charges) - Decimal(paid)  # negative => student credit


def sdict(s):
    b = outstanding(s.id)
    return dict(id=s.id, adm_no=s.adm_no, name=s.name, section=s.section, grade=s.grade,
                guardian_name=s.guardian_name, guardian_phone=s.guardian_phone, balance=str(b))


@bp.post("/students")
@need("student.write")
def add_student():
    d = body(); sec = d.get("section")
    if sec not in SECTIONS: raise ApiError("section must be primary or secondary")
    s = Student(adm_no=text(d, "adm_no", 32).upper(), name=text(d, "name"), section=sec, grade=text(d, "grade", 30),
                guardian_name=text(d, "guardian_name", required=False), guardian_phone=text(d, "guardian_phone", 20, False))
    db.session.add(s)
    try: db.session.flush()
    except IntegrityError: raise ApiError("Admission number exists", 409)
    audit("student_create", "student", s.id); db.session.commit()
    return jsonify(sdict(s)), 201


@bp.patch("/students/<int:sid>")
@need("student.write")
def update_student(sid):
    d = body()
    allowed = {"adm_no", "name", "section", "grade", "guardian_name", "guardian_phone"}
    if not d or set(d) - allowed:
        raise ApiError("Provide valid student fields to update")
    s = db.session.get(Student, sid)
    if not s: raise ApiError("Not found", 404)
    if "section" in d and d["section"] not in SECTIONS:
        raise ApiError("section must be primary or secondary")
    for field, maxlen in (("adm_no", 32), ("name", 120), ("grade", 30),
                          ("guardian_name", 120), ("guardian_phone", 20)):
        if field in d:
            value = text(d, field, maxlen, required=field not in ("guardian_name", "guardian_phone"))
            setattr(s, field, value.upper() if field == "adm_no" else value)
    if "section" in d:
        s.section = d["section"]
    try:
        db.session.flush()
    except IntegrityError:
        raise ApiError("Admission number exists", 409)
    audit("student_update", "student", s.id, fields=sorted(d))
    db.session.commit()
    return jsonify(sdict(s))


@bp.post("/students/<int:sid>/deactivate")
@need("student.write")
def deactivate_student(sid):
    s = db.session.get(Student, sid)
    if not s: raise ApiError("Not found", 404)
    if not s.active: raise ApiError("Student is already inactive", 409)
    s.active = False
    audit("student_deactivate", "student", s.id)
    db.session.commit()
    return jsonify(ok=True)


@bp.get("/students")
@need("student.read")
def students():
    q = request.args.get("q", "").strip()[:60]
    st = select(Student).where(Student.active).order_by(Student.adm_no).limit(100)
    if q:
        like = f"%{q}%"
        st = st.where(Student.name.ilike(like) | Student.adm_no.ilike(like) | Student.guardian_phone.ilike(like))
    return jsonify([sdict(s) for s in db.session.scalars(st)])


def _charge(student, term, desc, amount, uid):
    before = outstanding(student.id)
    inv = Invoice(student_id=student.id, term=term, description=desc, amount=amount, created_by=uid)
    db.session.add(inv); db.session.flush()
    credit_used = min(max(-before, Decimal(0)), amount)  # absorb existing overpayment credit
    ledger.post(f"Invoice {student.adm_no} {term}",
                [("1101", amount, 0), ("4001", 0, amount), ("2101", credit_used, 0), ("1101", 0, credit_used)],
                uid, "invoice", inv.id)
    return inv


@bp.post("/invoices/bulk")
@need("fee.write")
def bulk_invoice():
    """Fee structure in action: charge every active student of a grade. Amounts are data, never code."""
    d = body(); amount = dec(d.get("amount")); term = text(d, "term", 30); desc = text(d, "description", 200)
    st = select(Student).where(Student.active, Student.section == d.get("section"), Student.grade == text(d, "grade", 30))
    studs = db.session.scalars(st).all()
    if not studs: raise ApiError("No students match", 404)
    for s in studs: _charge(s, term, desc, amount, g.user.id)
    audit("invoice_bulk", count=len(studs), term=term, amount=amount); db.session.commit()
    return jsonify(charged=len(studs)), 201


@bp.post("/students/<int:sid>/invoices")
@need("fee.write")
def one_invoice(sid):
    d = body(); s = db.session.get(Student, sid)
    if not s: raise ApiError("Not found", 404)
    inv = _charge(s, text(d, "term", 30), text(d, "description", 200), dec(d.get("amount")), g.user.id)
    audit("invoice_create", "invoice", inv.id, amount=inv.amount); db.session.commit()
    return jsonify(id=inv.id, balance=str(outstanding(sid))), 201


@bp.get("/students/<int:sid>/statement")
@need("student.read")
def statement(sid):
    s = db.session.get(Student, sid)
    if not s: raise ApiError("Not found", 404)
    rows = [(i.created_at, "charge", i.description, i.amount) for i in db.session.scalars(select(Invoice).where(Invoice.student_id == sid))]
    for a, p in db.session.execute(select(Allocation, Payment).join(Payment).where(Allocation.student_id == sid, Payment.status == "confirmed")):
        rows.append((p.created_at, "payment", f"{p.receipt_no} {p.method}", -a.amount))
    rows.sort(key=lambda r: r[0]); run = Decimal(0); out = []
    for t, k, desc, amt in rows:
        run += Decimal(amt); out.append(dict(date=t.isoformat(), type=k, description=desc, amount=str(amt), running=str(run)))
    return jsonify(student=sdict(s), lines=out)


# ---------------- payments ----------------
def next_receipt():
    c = db.session.execute(select(Counter).where(Counter.name == "receipt").with_for_update()).scalar_one()
    c.value += 1  # row lock serialises concurrent bursars; UNIQUE(receipt_no) is the backstop
    return f"RCP-{time.strftime('%Y')}-{c.value:06d}"


@bp.post("/payments")
@need("payment.write")
def record_payment():
    d = body(); method = d.get("method")
    if method not in METHOD_ACCOUNT: raise ApiError("Unknown payment method")
    ref = (text(d, "reference", 64, required=(method == "mpesa")) or "").upper() or None
    amount = dec(d.get("amount")); allocs = d.get("allocations")
    if not isinstance(allocs, list) or not allocs or len(allocs) > 20: raise ApiError("allocations required (1-20)")
    parsed = [(a.get("student_id"), dec(a.get("amount"), "allocation amount")) for a in allocs if isinstance(a, dict)]
    if len(parsed) != len(allocs) or len({p[0] for p in parsed}) != len(parsed): raise ApiError("Invalid allocations")
    if sum(p[1] for p in parsed) != amount: raise ApiError("Allocations must add up exactly to the payment amount")
    if ref and db.session.scalar(select(Payment.id).where(Payment.method == method, Payment.reference == ref)):
        raise ApiError("Duplicate transaction reference", 409)
    pay = Payment(receipt_no=next_receipt(), method=method, reference=ref, payer=text(d, "payer", required=False),
                  amount=amount, recorded_by=g.user.id)
    db.session.add(pay); db.session.flush()
    applied_total = credit_total = Decimal(0)
    for sid, amt in sorted(parsed, key=lambda p: p[0] or 0):
        s = db.session.execute(select(Student).where(Student.id == sid, Student.active).with_for_update()).scalar_one_or_none()
        if not s: raise ApiError(f"Student {sid} not found", 404)
        owed = max(outstanding(sid), Decimal(0)); applied = min(owed, amt)
        applied_total += applied; credit_total += amt - applied
        db.session.add(Allocation(payment_id=pay.id, student_id=sid, amount=amt))
    ledger.post(f"Receipt {pay.receipt_no}", [(METHOD_ACCOUNT[method], amount, 0), ("1101", 0, applied_total),
                ("2101", 0, credit_total)], g.user.id, "payment", pay.id)
    audit("payment_record", "payment", pay.id, receipt=pay.receipt_no, amount=amount, method=method, ref=ref)
    try: db.session.commit()
    except IntegrityError:
        db.session.rollback(); raise ApiError("Duplicate transaction reference", 409)
    return jsonify(id=pay.id, receipt_no=pay.receipt_no, credit_created=str(credit_total)), 201


@bp.post("/payments/<int:pid>/reverse")
@need("payment.reverse")
def reverse_payment(pid):
    reason = text(body(), "reason", 300)
    if len(reason) < 5: raise ApiError("A meaningful reason is required")
    p = db.session.execute(select(Payment).where(Payment.id == pid).with_for_update()).scalar_one_or_none()
    if not p: raise ApiError("Not found", 404)
    if p.status != "confirmed": raise ApiError("Already reversed", 409)
    p.status, p.reversed_by, p.reversed_at, p.reverse_reason = "reversed", g.user.id, func.now(), reason
    ledger.reverse("payment", p.id, f"Reversal of {p.receipt_no}: {reason}", g.user.id)  # original kept intact
    audit("payment_reverse", "payment", p.id, reason=reason, receipt=p.receipt_no); db.session.commit()
    return jsonify(ok=True)


@bp.get("/payments/<int:pid>/receipt")
@need("student.read")
def receipt(pid):
    p = db.session.get(Payment, pid)
    if not p: raise ApiError("Not found", 404)
    rows = "".join(f"<tr><td>{escape(s.adm_no)} {escape(s.name)}</td><td>KSh {a.amount:,.2f}</td></tr>"
                   for a, s in db.session.execute(select(Allocation, Student).join(Student).where(Allocation.payment_id == pid)))
    st = "<h2 style='color:red'>REVERSED</h2>" if p.status == "reversed" else ""
    html = (f"<h1>Official Receipt {escape(p.receipt_no)}</h1>{st}<p>Date: {p.created_at:%Y-%m-%d %H:%M} UTC<br>"
            f"Method: {escape(p.method)} Ref: {escape(p.reference or '-')}<br>Payer: {escape(p.payer or '-')}</p>"
            f"<table border=1 cellpadding=6>{rows}</table><h3>Total: KSh {p.amount:,.2f}</h3>")
    return Response(html, mimetype="text/html")


# ---------------- expenses (record -> approve -> pay) ----------------
@bp.post("/expenses")
@need("expense.write")
def add_expense():
    d = body(); cat = d.get("category")
    if cat not in CATEGORY_ACCOUNT: raise ApiError("Unknown category")
    e = Expense(description=text(d, "description", 300), amount=dec(d.get("amount")), category=cat,
                supplier=text(d, "supplier", required=False), invoice_ref=text(d, "invoice_ref", 64, False), recorded_by=g.user.id)
    db.session.add(e); db.session.flush(); audit("expense_record", "expense", e.id, amount=e.amount)
    db.session.commit(); return jsonify(id=e.id), 201


def _expense(eid, status):
    e = db.session.execute(select(Expense).where(Expense.id == eid).with_for_update()).scalar_one_or_none()
    if not e: raise ApiError("Not found", 404)
    if e.status != status: raise ApiError(f"Expense is {e.status}, expected {status}", 409)
    return e


@bp.post("/expenses/<int:eid>/approve")
@need("expense.approve")
def approve(eid):
    e = _expense(eid, "pending")
    if e.recorded_by == g.user.id: raise ApiError("You cannot approve an expense you recorded", 403)
    e.status, e.approved_by = "approved", g.user.id  # approval != payment
    audit("expense_approve", "expense", e.id); db.session.commit(); return jsonify(ok=True)


@bp.post("/expenses/<int:eid>/reject")
@need("expense.approve")
def reject(eid):
    e = _expense(eid, "pending"); e.status = "rejected"
    audit("expense_reject", "expense", e.id); db.session.commit(); return jsonify(ok=True)


@bp.post("/expenses/<int:eid>/pay")
@need("expense.pay")
def pay_expense(eid):
    d = body(); m = d.get("method")
    if m not in METHOD_ACCOUNT: raise ApiError("Unknown payment method")
    e = _expense(eid, "approved"); e.status, e.paid_by, e.pay_method = "paid", g.user.id, m
    ledger.post(f"Expense #{e.id} {e.description[:60]}", [(CATEGORY_ACCOUNT[e.category], e.amount, 0),
                (METHOD_ACCOUNT[m], 0, e.amount)], g.user.id, "expense", e.id)
    audit("expense_pay", "expense", e.id, amount=e.amount, method=m); db.session.commit(); return jsonify(ok=True)


@bp.get("/expenses")
@need("report.read")
def expenses():
    return jsonify([dict(id=e.id, description=e.description, amount=str(e.amount), category=e.category,
                         status=e.status, supplier=e.supplier) for e in db.session.scalars(select(Expense).order_by(Expense.id.desc()).limit(200))])


# ---------------- reports ----------------
@bp.get("/reports/dashboard")
@need("report.read")
def dashboard():
    tb = {r["code"]: Decimal(r["balance"]) for r in ledger.trial_balance()}
    billed = db.session.scalar(select(func.coalesce(func.sum(Invoice.amount), 0)))
    coll = db.session.scalar(select(func.coalesce(func.sum(Payment.amount), 0)).where(Payment.status == "confirmed"))
    spent = db.session.scalar(select(func.coalesce(func.sum(Expense.amount), 0)).where(Expense.status == "paid"))
    return jsonify(billed=str(billed), collected=str(coll), receivables=str(tb["1101"]), expenditure=str(spent),
                   cash_available=str(tb["1001"] + tb["1002"] + tb["1003"]), students=db.session.scalar(select(func.count(Student.id)).where(Student.active)))


@bp.get("/reports/arrears")
@need("report.read")
def arrears():
    rows = [sdict(s) for s in db.session.scalars(select(Student).where(Student.active).order_by(Student.section, Student.grade))]
    rows = [r for r in rows if Decimal(r["balance"]) > 0]
    if request.args.get("format") == "csv":
        buf = io.StringIO(); w = csv.writer(buf); w.writerow(["adm_no", "name", "section", "grade", "balance"])
        for r in rows:  # neutralise spreadsheet formula injection
            w.writerow([("'" + str(v) if str(v)[:1] in "=+-@" else v) for v in (r["adm_no"], r["name"], r["section"], r["grade"], r["balance"])])
        return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=arrears.csv"})
    return jsonify(rows)


@bp.get("/reports/collections")
@need("report.read")
def collections():
    q = (select(Student.section, Payment.method, func.sum(Allocation.amount)).join(Payment, Payment.id == Allocation.payment_id)
         .join(Student, Student.id == Allocation.student_id).where(Payment.status == "confirmed").group_by(Student.section, Payment.method))
    return jsonify([dict(section=s, method=m, total=str(t)) for s, m, t in db.session.execute(q)])


@bp.get("/reports/trial-balance")
@need("report.read")
def trial():
    tb = ledger.trial_balance()
    return jsonify(accounts=tb, balanced=sum(Decimal(a["debit"]) for a in tb) == sum(Decimal(a["credit"]) for a in tb))


@bp.get("/audit")
@need("audit.read")
def audit_log():
    return jsonify([dict(ts=a.ts.isoformat(), user=a.user, ip=a.ip, action=a.action, entity=a.entity, entity_id=a.entity_id,
                         detail=a.detail) for a in db.session.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(300))])
