# School Bursar Management System
Online Flask + PostgreSQL finance system for a combined primary/secondary school (KSh, M-Pesa).

## Run
```
pip install -r requirements.txt
export DATABASE_URL=postgresql://user:pass@host/bursar SECRET_KEY=$(python -c "import secrets;print(secrets.token_hex(32))")
flask --app app init-db
flask --app app create-admin yourname
gunicorn "app:create_app()"        # set APP_ENV=production behind HTTPS
pytest                              # 6 financial/security tests
```
## Backend safeguards
- Money is `Decimal`/`NUMERIC(14,2)`; amounts validated (positive, 2dp, capped).
- Double-entry ledger: every invoice/payment/expense posts a balanced journal; unbalanced posts are refused; `/api/reports/trial-balance` proves it.
- Append-only: ledger, audit log, invoices, allocations cannot be updated/deleted (ORM guards); payments are immutable except reversal, which keeps the original and posts a contra journal with a mandatory reason.
- Receipt numbers from a row-locked counter + UNIQUE constraint (never reused); UNIQUE(method, reference) blocks duplicate M-Pesa refs; student rows locked during allocation.
- Balances are always computed from charges and confirmed allocations, never typed. Overpayments become student credit (liability 2101), not lost.
- RBAC enforced server-side on every route; separation of duties (recorder cannot approve; approval is not payment; only principal/admin reverse payments).
- Sessions: HttpOnly, SameSite, Secure (prod), 30-min expiry, CSRF token on all writes, login lockout (5 fails/15 min), timing-safe login, password policy, security headers + CSP, no stack traces to clients, CSV formula-injection neutralised, HTML escaped.
- Everything is audited (who/when/IP/action), including failed logins.

## Production hardening still needed
Run the DB app role without UPDATE/DELETE on `journal*`, `audit_log`, `invoice`, `allocation`; use a shared store (Redis) for lockouts if running multiple workers; schedule and test `pg_dump` restores; add Daraja M-Pesa, parent portal, SMS, PDF/Excel export, supplier invoices and bank reconciliation (v2); have an accountant validate treatment and Kenyan statutory/tax requirements before live use.
