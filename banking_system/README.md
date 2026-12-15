# Banking System (Flask + MySQL)

## Requirements
- Python 3.10+
- MySQL 8.0+ (XAMPP's MySQL/MariaDB also works)

## Run
```
pip install -r requirements.txt
python setup_db.py --reset        # creates the banking_system database, tables, procedures and sample data
python app.py                     # open http://127.0.0.1:5000
```
Database settings come from environment variables (defaults: host 127.0.0.1, port 3306, user root, empty password):
`DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`.

Sample logins: `admin` / `admin123` and `teller` / `teller123`.

## Test
`python tests/test_crud.py` rebuilds the database and runs the CRUD checks against MySQL.

## Where the logic lives
- `schema.sql` - tables, constraints, triggers (no edit/delete of transactions, transfers, audit log), views and the stored procedures that post money (`sp_deposit`, `sp_withdraw`, `sp_transfer`, `sp_reverse`, `sp_open_account`, `sp_set_account_status`).
- `app.py` - routes: clients, accounts, transactions, transfers, users, audit log, reports.
