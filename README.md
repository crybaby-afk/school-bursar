# School Bursar Management System
Online Flask + PostgreSQL finance system for a combined primary/secondary school (KSh, M-Pesa).

## Run locally
```
pip install -r requirements.txt
export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
flask --app app init-db
flask --app app create-admin admin
flask --app app run
```
The local default database is SQLite at `instance/dev.db`. `create-admin` prompts for a password; there is no default login. Open the URL printed by Flask and sign in with the username and password you created.

To run with PostgreSQL, set `DATABASE_URL` to your PostgreSQL connection string before `init-db`. For production, also set `APP_ENV=production`, use a long random `SECRET_KEY` from the hosting platform's secret manager, and run behind HTTPS. Never commit production secrets or a production database URL.

## Workflows
- Role-aware browser UI for student registration, editing and deactivation; individual and class-wide fee invoices; payment allocation and receipts; expense recording, approval and payment; statements; and reports.
- Student balances, invoices, payments and expenses are still enforced by the server API; hiding a UI control is not an authorization boundary.

## Backend safeguards
- Money is `Decimal`/`NUMERIC(14,2)`; amounts validated (positive, 2dp, capped).
- Double-entry ledger: every invoice/payment/expense posts a balanced journal; unbalanced posts are refused; `/api/reports/trial-balance` proves it.
- Append-only: ledger, audit log, invoices, allocations cannot be updated/deleted (ORM guards); payments are immutable except reversal, which keeps the original and posts a contra journal with a mandatory reason.
- Receipt numbers from a row-locked counter + UNIQUE constraint (never reused); UNIQUE(method, reference) blocks duplicate M-Pesa refs; student rows locked during allocation.
- Balances are always computed from charges and confirmed allocations, never typed. Overpayments become student credit (liability 2101), not lost.
- RBAC enforced server-side on every route; separation of duties (recorder cannot approve; approval is not payment; only principal/admin reverse payments).
- Sessions: HttpOnly, SameSite, Secure (prod), 30-min expiry, CSRF token on all writes, login lockout (5 fails/15 min per application process), timing-safe login, password policy, security headers + CSP, no stack traces to clients, CSV formula-injection neutralised, HTML escaped.
- Everything is audited (who/when/IP/action), including failed logins.

## Backups and restore checks
For PostgreSQL, take an encrypted, access-controlled custom-format backup and test restoring it into a separate database regularly:
```
pg_dump --format=custom "$DATABASE_URL" --file=bursar-backup.dump
createdb bursar_restore_test
pg_restore --dbname=bursar_restore_test bursar-backup.dump
```
Keep backups outside the application host, restrict access, and follow your school's retention policy. Do not test restoration against the live database. For SQLite development, stop the app before copying `instance/dev.db`.

## Before production
- Use a PostgreSQL application role that cannot update or delete `journal*`, `audit_log`, `invoice`, or `allocation`; test migrations and restores first.
- The login lockout counter is process-local. Configure a shared store before running multiple Gunicorn workers or instances; otherwise lockout limits are not global.
- Set secrets in the hosting platform, terminate TLS at a trusted HTTPS proxy, and verify secure-cookie behavior in that environment.
- Have an accountant validate accounting treatment and Kenyan statutory/tax requirements before using this for live school finances.
- M-Pesa Daraja, parent portal, SMS, PDF/Excel export, supplier invoices, and bank reconciliation are not implemented.

## Tests
Run `python -m pytest`. GitHub Actions also runs the test suite for pushes and pull requests.
