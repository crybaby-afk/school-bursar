"""Data model. Money is Numeric(14,2)/Decimal only. Financial rows are append-only."""
import json
from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event, inspect, UniqueConstraint

db = SQLAlchemy()
now = lambda: datetime.now(timezone.utc)
Money = lambda: db.Numeric(14, 2)

ACCOUNTS = [
    ("1001", "Cash", "asset"), ("1002", "Bank", "asset"), ("1003", "M-Pesa", "asset"),
    ("1101", "Student fee receivables", "asset"),
    ("2001", "Supplier payables", "liability"), ("2101", "Student credits (overpayments)", "liability"),
    ("4001", "Tuition & fee income", "income"), ("4002", "Other school income", "income"),
    ("5001", "Salaries", "expense"), ("5002", "Food", "expense"), ("5003", "Utilities", "expense"),
    ("5004", "Stationery", "expense"), ("5005", "Maintenance", "expense"), ("5006", "Transport", "expense"),
    ("5007", "Infrastructure", "expense"), ("5008", "Administration", "expense"),
]
CATEGORY_ACCOUNT = {"salaries": "5001", "food": "5002", "utilities": "5003", "stationery": "5004",
                    "maintenance": "5005", "transport": "5006", "infrastructure": "5007", "administration": "5008"}
METHOD_ACCOUNT = {"cash": "1001", "cheque": "1002", "bank": "1002", "mpesa": "1003"}


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=now)


class Student(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    adm_no = db.Column(db.String(32), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    section = db.Column(db.String(10), nullable=False)  # primary | secondary
    grade = db.Column(db.String(30), nullable=False)
    guardian_name = db.Column(db.String(120))
    guardian_phone = db.Column(db.String(20))
    active = db.Column(db.Boolean, default=True, nullable=False)


class Invoice(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("student.id"), nullable=False, index=True)
    term = db.Column(db.String(30), nullable=False)
    description = db.Column(db.String(200), nullable=False)
    amount = db.Column(Money(), nullable=False)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=now)


class Payment(db.Model):
    __table_args__ = (UniqueConstraint("method", "reference", name="uq_payment_method_ref"),)
    id = db.Column(db.Integer, primary_key=True)
    receipt_no = db.Column(db.String(32), unique=True, nullable=False)  # never reused
    method = db.Column(db.String(10), nullable=False)
    reference = db.Column(db.String(64))
    payer = db.Column(db.String(120))
    amount = db.Column(Money(), nullable=False)
    status = db.Column(db.String(10), default="confirmed", nullable=False)  # confirmed | reversed
    recorded_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=now)
    reversed_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    reversed_at = db.Column(db.DateTime(timezone=True))
    reverse_reason = db.Column(db.String(300))


class Allocation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    payment_id = db.Column(db.Integer, db.ForeignKey("payment.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("student.id"), nullable=False, index=True)
    amount = db.Column(Money(), nullable=False)


class Counter(db.Model):
    name = db.Column(db.String(30), primary_key=True)
    value = db.Column(db.Integer, default=0, nullable=False)


class Account(db.Model):
    code = db.Column(db.String(10), primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    type = db.Column(db.String(12), nullable=False)


class Journal(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    memo = db.Column(db.String(300), nullable=False)
    ref_type = db.Column(db.String(20))
    ref_id = db.Column(db.Integer)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime(timezone=True), default=now)
    lines = db.relationship("JournalLine", backref="journal")


class JournalLine(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    journal_id = db.Column(db.Integer, db.ForeignKey("journal.id"), nullable=False, index=True)
    account_code = db.Column(db.String(10), db.ForeignKey("account.code"), nullable=False)
    debit = db.Column(Money(), default=0, nullable=False)
    credit = db.Column(Money(), default=0, nullable=False)


class Expense(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    description = db.Column(db.String(300), nullable=False)
    amount = db.Column(Money(), nullable=False)
    category = db.Column(db.String(30), nullable=False)
    supplier = db.Column(db.String(120))
    invoice_ref = db.Column(db.String(64))
    status = db.Column(db.String(10), default="pending", nullable=False)  # pending|approved|rejected|paid
    recorded_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    approved_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    paid_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    pay_method = db.Column(db.String(10))
    created_at = db.Column(db.DateTime(timezone=True), default=now)


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ts = db.Column(db.DateTime(timezone=True), default=now)
    user = db.Column(db.String(64))
    ip = db.Column(db.String(45))
    action = db.Column(db.String(40), nullable=False)
    entity = db.Column(db.String(30))
    entity_id = db.Column(db.Integer)
    detail = db.Column(db.Text)


# ---- integrity guards: append-only ledger/audit, immutable payment facts ----
def _forbid(*_a):
    raise RuntimeError("This record is append-only and cannot be modified or deleted.")

for _c in (AuditLog, Journal, JournalLine, Allocation, Invoice, Payment, Expense):
    event.listen(_c, "before_delete", _forbid)
for _c in (AuditLog, Journal, JournalLine, Allocation, Invoice):
    event.listen(_c, "before_update", _forbid)

@event.listens_for(Payment, "before_update")
def _payment_guard(_m, _c, t):
    st = inspect(t)
    for f in ("amount", "method", "reference", "receipt_no", "recorded_by"):
        if st.attrs[f].history.has_changes():
            _forbid()

@event.listens_for(Expense, "before_update")
def _expense_guard(_m, _c, t):
    st = inspect(t)
    for f in ("amount", "category", "recorded_by"):
        if st.attrs[f].history.has_changes():
            _forbid()


def seed_core():
    for code, name, typ in ACCOUNTS:
        if not db.session.get(Account, code):
            db.session.add(Account(code=code, name=name, type=typ))
    if not db.session.get(Counter, "receipt"):
        db.session.add(Counter(name="receipt", value=0))
    db.session.commit()
