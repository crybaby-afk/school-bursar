from decimal import Decimal
import pytest
from werkzeug.security import generate_password_hash
from app import create_app
from app.models import db, seed_core, User, Payment, AuditLog
from app.routes import _fails


@pytest.fixture()
def app():
    _fails.clear()
    a = create_app({"SQLALCHEMY_DATABASE_URI": "sqlite://", "TESTING": True})
    with a.app_context():
        db.create_all(); seed_core()
        for n, r in [("adm", "admin"), ("bur", "bursar"), ("pri", "principal"), ("acc", "accountant")]:
            db.session.add(User(username=n, password_hash=generate_password_hash("Passw0rd!!"), role=r))
        db.session.commit()
        yield a


def login(app, name):
    c = app.test_client(); r = c.post("/api/login", json={"username": name, "password": "Passw0rd!!"})
    assert r.status_code == 200; c.h = {"X-CSRF-Token": r.json["csrf"]}; return c


def setup_student(app):
    b = login(app, "bur")
    sid = b.post("/api/students", json={"adm_no": "a1", "name": "John", "section": "secondary", "grade": "Form 2"}, headers=b.h).json["id"]
    assert b.post(f"/api/students/{sid}/invoices", json={"term": "T1", "description": "Fees", "amount": "30000"}, headers=b.h).status_code == 201
    return b, sid


def pay(b, sid, amt, ref, method="mpesa"):
    return b.post("/api/payments", json={"method": method, "reference": ref, "amount": amt, "allocations": [{"student_id": sid, "amount": amt}]}, headers=b.h)


def test_balance_partial_and_overpayment(app):
    b, sid = setup_student(app)
    assert pay(b, sid, "10000", "AAA1").status_code == 201
    assert b.get("/api/students").json[0]["balance"] == "20000.00"
    r = pay(b, sid, "25000", "AAA2"); assert r.json["credit_created"] == "5000.00"
    assert b.get("/api/students").json[0]["balance"] == "-5000.00"
    tb = b.get("/api/reports/trial-balance").json; assert tb["balanced"]


def test_duplicate_reference_and_bad_amounts(app):
    b, sid = setup_student(app)
    assert pay(b, sid, "100", "DUP").status_code == 201
    assert pay(b, sid, "100", "dup").status_code == 409
    for bad in ("-5", "0", "1.234", "abc", "1e9"):
        assert pay(b, sid, bad, "X" + bad).status_code == 400


def test_receipts_unique_and_reversal_keeps_record(app):
    b, sid = setup_student(app); r1 = pay(b, sid, "100", "R1").json; r2 = pay(b, sid, "100", "R2").json
    assert r1["receipt_no"] != r2["receipt_no"]
    assert b.post(f"/api/payments/{r1['id']}/reverse", json={"reason": "wrong"}, headers=b.h).status_code == 403  # bursar can't
    p = login(app, "pri")
    assert p.post(f"/api/payments/{r1['id']}/reverse", json={"reason": "x"}, headers=p.h).status_code == 400
    assert p.post(f"/api/payments/{r1['id']}/reverse", json={"reason": "entered twice"}, headers=p.h).status_code == 200
    assert b.get("/api/students").json[0]["balance"] == "29900.00"
    with app.app_context():
        assert db.session.get(Payment, r1["id"]).status == "reversed"
    assert p.get("/api/reports/trial-balance").json["balanced"]


def test_expense_separation_of_duties(app):
    b = login(app, "bur"); eid = b.post("/api/expenses", json={"description": "Maize", "amount": "5000", "category": "food"}, headers=b.h).json["id"]
    assert b.post(f"/api/expenses/{eid}/pay", json={"method": "cash"}, headers=b.h).status_code == 409  # not approved
    assert b.post(f"/api/expenses/{eid}/approve", headers=b.h).status_code == 403
    p = login(app, "pri"); assert p.post(f"/api/expenses/{eid}/approve", headers=p.h).status_code == 200
    assert b.post(f"/api/expenses/{eid}/pay", json={"method": "cash"}, headers=b.h).status_code == 200
    assert b.get("/api/expenses").json[0]["status"] == "paid"


def test_auth_csrf_rbac_lockout(app):
    c = app.test_client()
    assert c.get("/api/students").status_code == 401
    b = login(app, "bur")
    assert b.post("/api/students", json={}).status_code == 403  # no CSRF
    assert b.get("/api/audit").status_code == 403
    assert b.post("/api/users", json={}, headers=b.h).status_code == 403
    a = login(app, "acc"); assert a.post("/api/expenses", json={}, headers=a.h).status_code == 403
    for _ in range(5): c.post("/api/login", json={"username": "bur", "password": "bad"})
    assert c.post("/api/login", json={"username": "bur", "password": "Passw0rd!!"}).status_code == 429


def test_audit_append_only(app):
    with app.app_context():
        db.session.add(AuditLog(action="t")); db.session.commit()
        row = db.session.query(AuditLog).first(); row.action = "tampered"
        with pytest.raises(RuntimeError): db.session.commit()


def test_student_edit_deactivate_and_session_restore(app):
    b, sid = setup_student(app)
    session_info = b.get("/api/session")
    assert session_info.status_code == 200
    assert session_info.json["username"] == "bur"
    assert session_info.json["csrf"] == b.h["X-CSRF-Token"]

    updated = b.patch(f"/api/students/{sid}", json={"name": "Jane", "guardian_phone": "0712345678"}, headers=b.h)
    assert updated.status_code == 200
    assert updated.json["name"] == "Jane"
    assert updated.json["guardian_phone"] == "0712345678"
    assert b.patch(f"/api/students/{sid}", json={"section": "tertiary"}, headers=b.h).status_code == 400

    assert b.post(f"/api/students/{sid}/deactivate", json={}, headers=b.h).status_code == 200
    assert b.get("/api/students").json == []
    assert b.post(f"/api/students/{sid}/deactivate", json={}, headers=b.h).status_code == 409
