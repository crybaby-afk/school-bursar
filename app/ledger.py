"""Double-entry posting. Refuses unbalanced journals."""
from decimal import Decimal
from sqlalchemy import select, func
from .models import db, Journal, JournalLine, Account


def post(memo, lines, user_id, ref_type=None, ref_id=None):
    """lines: [(account_code, debit, credit)]. Zero lines dropped; debits must equal credits."""
    lines = [(a, Decimal(d), Decimal(c)) for a, d, c in lines if Decimal(d) or Decimal(c)]
    if not lines or sum(l[1] for l in lines) != sum(l[2] for l in lines):
        raise ValueError("Unbalanced journal")
    if any(d < 0 or c < 0 or (d and c) for _, d, c in lines):
        raise ValueError("Invalid journal line")
    j = Journal(memo=memo, ref_type=ref_type, ref_id=ref_id, created_by=user_id)
    db.session.add(j)
    for a, d, c in lines:
        j.lines.append(JournalLine(account_code=a, debit=d, credit=c))
    return j


def reverse(ref_type, ref_id, memo, user_id):
    for j in db.session.scalars(select(Journal).where(Journal.ref_type == ref_type, Journal.ref_id == ref_id)).all():
        post(memo, [(l.account_code, l.credit, l.debit) for l in j.lines], user_id, ref_type + "-rev", ref_id)


def trial_balance():
    rows = db.session.execute(
        select(Account.code, Account.name, Account.type,
               func.coalesce(func.sum(JournalLine.debit), 0), func.coalesce(func.sum(JournalLine.credit), 0))
        .outerjoin(JournalLine, JournalLine.account_code == Account.code)
        .group_by(Account.code, Account.name, Account.type).order_by(Account.code)).all()
    return [dict(code=c, name=n, type=t, debit=str(d), credit=str(cr), balance=str(Decimal(d) - Decimal(cr)))
            for c, n, t, d, cr in rows]
