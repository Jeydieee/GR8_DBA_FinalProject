"""End-to-end CRUD test against a real MySQL database.

Rebuilds the database, then drives the Flask app with its test client and
checks the results straight from MySQL. Run:  python tests/test_crud.py
"""
import os
import re
import subprocess
import sys
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("DB_NAME", "banking_system")
subprocess.run([sys.executable, "-I", os.path.join(ROOT, "setup_db.py"), "--reset"], check=True,
               stdout=subprocess.DEVNULL, cwd=ROOT)

import pymysql  # noqa: E402
import app as bank  # noqa: E402

bank.app.config["TESTING"] = True
results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond)))
    print(("PASS  " if cond else "FAIL  ") + name + (f"   [{extra}]" if (extra and not cond) else ""))


def sql(q, args=()):
    conn = pymysql.connect(**{**bank.DB, "autocommit": True})
    try:
        with conn.cursor() as cur:
            cur.execute(q, args)
            return cur.fetchall()
    finally:
        conn.close()


def one(q, args=()):
    r = sql(q, args)
    return r[0] if r else None


class Client:
    def __init__(self):
        self.c = bank.app.test_client()

    def token(self):
        with self.c.session_transaction() as s:
            return s.get("csrf", "")

    def get(self, url, **kw):
        return self.c.get(url, **kw)

    def post(self, url, data=None, token=True, follow=False, **kw):
        data = dict(data or {})
        if token:
            self.c.get("/login")           # makes sure a csrf token exists
            data["csrf_token"] = self.token()
        return self.c.post(url, data=data, follow_redirects=follow, **kw)

    def login(self, user, pw):
        return self.post("/login", {"username": user, "password": pw})

    def text(self, r):
        return r.get_data(as_text=True)


def flashed(r, c):
    return re.findall(r'class="flash \w+">([^<]+)<', c.text(r))


def bal(acc_id):
    return one("SELECT balance FROM Account WHERE account_id=%s", (acc_id,))["balance"]


admin, teller, anon = Client(), Client(), Client()

# ---------------------------------------------------------------- auth
r = anon.get("/clients")
check("anonymous user is redirected to login", r.status_code == 302 and "/login" in r.location)
r = anon.login("admin", "wrong")
check("wrong password rejected", "Invalid username or password" in anon.text(r))
r = anon.post("/login", {"username": "admin", "password": "admin123"}, token=False)
check("POST without CSRF token is refused (400)", r.status_code == 400)
check("admin login works", admin.login("admin", "admin123").status_code == 302)
check("teller login works", teller.login("teller", "teller123").status_code == 302)
check("LOGIN is written to the audit log", one("SELECT COUNT(*) n FROM Audit_Log WHERE action='LOGIN'")["n"] >= 3)

# ---------------------------------------------------------------- clients: create/read/update/soft-delete
new_client = {"first_name": "Test", "last_name": "Client", "birth_date": "1999-05-05", "address": "1 Test St",
              "phone": "09999999999", "email": "t@example.com", "id_type": "PhilSys", "id_number": "9999-0000-1111"}
r = teller.post("/clients/new", new_client)
cid = one("SELECT client_id FROM Client WHERE id_number='9999-0000-1111'")
check("CREATE client (teller)", r.status_code == 302 and cid is not None)
cid = cid["client_id"]
r = teller.post("/clients/new", new_client)
check("duplicate ID type+number rejected", "already exists" in teller.text(r), flashed(r, teller))
r = teller.post("/clients/new", {**new_client, "id_number": "x", "birth_date": "2999-01-01"})
check("future birth date rejected", "valid birth date" in teller.text(r))
r = teller.get("/clients?q=Client")
check("READ: search finds the client", "Test" in teller.text(r) and r.status_code == 200)
r = teller.get(f"/clients/{cid}")
check("READ: client profile page", r.status_code == 200 and "09999999999" in teller.text(r))
r = teller.post(f"/clients/{cid}/edit", {**new_client, "phone": "09123456789", "last_name": "Edited"})
row = one("SELECT last_name, phone FROM Client WHERE client_id=%s", (cid,))
check("UPDATE client details", row["last_name"] == "Edited" and row["phone"] == "09123456789")
check("UPDATE client is audited", one("SELECT COUNT(*) n FROM Audit_Log WHERE table_name='Client' AND record_id=%s AND action='UPDATE'", (cid,))["n"] == 1)
r = teller.post(f"/clients/{cid}/status")
check("teller cannot deactivate a client (403)", r.status_code == 403)
r = admin.post(f"/clients/{cid}/status")
check("SOFT DELETE client (admin) sets status=inactive, row kept",
      one("SELECT status FROM Client WHERE client_id=%s", (cid,))["status"] == "inactive")
r = admin.post("/accounts/new", {"client_id": cid, "type_id": 1, "branch_id": 1})
check("cannot open account for inactive client", "inactive client" in admin.text(r), flashed(r, admin))
admin.post(f"/clients/{cid}/status")
check("client can be reactivated", one("SELECT status FROM Client WHERE client_id=%s", (cid,))["status"] == "active")

# ---------------------------------------------------------------- accounts
r = teller.post("/accounts/new", {"client_id": cid, "type_id": 1, "branch_id": 1, "joint_id": 1, "initial": "1,000.00"})
acc = one("SELECT a.account_id, a.account_no, a.balance FROM Account a JOIN Account_Holder h ON h.account_id=a.account_id WHERE h.client_id=%s AND h.holder_role='primary'", (cid,))
check("CREATE account with joint holder and initial deposit", r.status_code == 302 and acc and acc["balance"] == Decimal("1000.00"), acc)
acc_id = acc["account_id"]
check("account number generated", re.fullmatch(r"SAV-01-\d{8}", acc["account_no"]) is not None, acc["account_no"])
check("2 holders on the account (1 primary, 1 joint)", one("SELECT COUNT(*) n, SUM(holder_role='primary') p FROM Account_Holder WHERE account_id=%s", (acc_id,)) == {"n": 2, "p": Decimal(1)})
r = teller.get("/accounts?q=Edited")
check("READ: account list search by holder name", acc["account_no"] in teller.text(r))
r = teller.get(f"/accounts/{acc_id}")
check("READ: account detail with statement", r.status_code == 200 and "Opening deposit" in teller.text(r))
r = teller.post(f"/accounts/{acc_id}/holders", {"client_id": 3})
check("add another joint holder", one("SELECT COUNT(*) n FROM Account_Holder WHERE account_id=%s", (acc_id,))["n"] == 3)
try:
    sql("INSERT INTO Account_Holder VALUES (%s,%s,'primary')", (acc_id, 4))
    check("DB rejects a second primary holder", False)
except pymysql.MySQLError as e:
    check("DB rejects a second primary holder", "primary holder" in str(e))

# ---------------------------------------------------------------- deposits / withdrawals
r = teller.post("/transactions/new", {"type": "deposit", "account_id": acc_id, "amount": "500.50", "remarks": "test"})
check("CREATE deposit updates balance", bal(acc_id) == Decimal("1500.50"), bal(acc_id))
t1 = one("SELECT * FROM `Transaction` WHERE account_id=%s ORDER BY transaction_id DESC LIMIT 1", (acc_id,))
check("balance_after recorded on the transaction", t1["balance_after"] == Decimal("1500.50") and t1["txn_type"] == "deposit")
check("redirected to receipt and receipt renders", r.status_code == 302 and teller.get(r.location).status_code == 200)
r = teller.post("/transactions/new", {"type": "deposit", "account_id": acc_id, "amount": "0"})
check("zero amount rejected", bal(acc_id) == Decimal("1500.50"))
r = teller.post("/transactions/new", {"type": "deposit", "account_id": acc_id, "amount": "-5"})
check("negative amount rejected", bal(acc_id) == Decimal("1500.50"))
r = teller.post("/transactions/new", {"type": "withdrawal", "account_id": acc_id, "amount": "200"})
check("withdrawal reduces balance", bal(acc_id) == Decimal("1300.50"))
r = teller.post("/transactions/new", {"type": "withdrawal", "account_id": acc_id, "amount": "900"})
check("withdrawal below minimum balance (500) rejected", bal(acc_id) == Decimal("1300.50") and "minimum balance" in teller.text(r), flashed(r, teller))
r = teller.post("/transactions/new", {"type": "withdrawal", "account_id": acc_id, "amount": "999999"})
check("overdraft rejected", bal(acc_id) == Decimal("1300.50") and "Insufficient funds" in teller.text(r))

# ---------------------------------------------------------------- transfers (atomic)
src, dst = acc_id, 3
b_src, b_dst = bal(src), bal(dst)
r = teller.post("/transfers/new", {"from_id": src, "to_id": dst, "amount": "300", "purpose": "unit test"})
check("CREATE transfer moves money both ways", bal(src) == b_src - 300 and bal(dst) == b_dst + 300)
tr = one("SELECT * FROM Transfer ORDER BY transfer_id DESC LIMIT 1")
pair = sql("SELECT txn_type FROM `Transaction` WHERE transaction_id IN (%s,%s) ORDER BY txn_type", (tr["debit_txn_id"], tr["credit_txn_id"]))
check("transfer = 1 transfer_out + 1 transfer_in", [p["txn_type"] for p in pair] == ["transfer_in", "transfer_out"])
b_src, b_dst = bal(src), bal(dst)
r = teller.post("/transfers/new", {"from_id": src, "to_id": dst, "amount": "5000"})
check("failed transfer changes nothing (all or nothing)", bal(src) == b_src and bal(dst) == b_dst)
r = teller.post("/transfers/new", {"from_id": src, "to_id": src, "amount": "1"})
check("transfer to the same account rejected", "different" in teller.text(r))
r = teller.get("/transfers")
check("READ: transfer log", r.status_code == 200 and "unit test" in teller.text(r))

# ---------------------------------------------------------------- immutability and reversal
tid = one("SELECT transaction_id FROM `Transaction` WHERE account_id=%s AND txn_type='deposit' ORDER BY transaction_id DESC LIMIT 1", (acc_id,))["transaction_id"]
for stmt, label in [("UPDATE `Transaction` SET amount=1 WHERE transaction_id=%s", "UPDATE"), ("DELETE FROM `Transaction` WHERE transaction_id=%s", "DELETE")]:
    try:
        sql(stmt, (tid,))
        check(f"DB blocks {label} on Transaction", False)
    except pymysql.MySQLError as e:
        check(f"DB blocks {label} on Transaction", e.args[0] == 1644)
try:
    sql("DELETE FROM Transfer WHERE transfer_id=%s", (tr["transfer_id"],))
    check("DB blocks DELETE on Transfer", False)
except pymysql.MySQLError as e:
    check("DB blocks DELETE on Transfer", e.args[0] == 1644)
check("teller cannot reverse (403)", teller.post(f"/transactions/{tid}/reverse", {"remarks": "x"}).status_code == 403)
before = bal(acc_id)
r = admin.post(f"/transactions/{tid}/reverse", {"remarks": "entered twice"})
rev = one("SELECT * FROM `Transaction` WHERE reverses_txn_id=%s", (tid,))
check("REVERSAL adds a linked entry and fixes the balance", rev and rev["txn_type"] == "reversal" and bal(acc_id) == before - Decimal("500.50"), rev)
r = admin.post(f"/transactions/{tid}/reverse", {"remarks": "again"}, follow=True)
check("same transaction cannot be reversed twice", "already been reversed" in admin.text(r), flashed(r, admin))
check("original transaction still on record", one("SELECT COUNT(*) n FROM `Transaction` WHERE transaction_id=%s", (tid,))["n"] == 1)
tt = one("SELECT transaction_id FROM `Transaction` WHERE txn_type='transfer_out' LIMIT 1")["transaction_id"]
r = admin.post(f"/transactions/{tt}/reverse", {"remarks": "x"}, follow=True)
check("transfer legs cannot be reversed individually", "Only deposits and withdrawals" in admin.text(r))


# a transfer whose second step fails must undo the first step
admin.post("/accounts/8/status", {"status": "frozen"})
b1, b8 = bal(1), bal(8)
r = teller.post("/transfers/new", {"from_id": 1, "to_id": 8, "amount": "100"}, follow=True)
check("transfer to a frozen account fails and rolls back the debit", "not active" in teller.text(r) and bal(1) == b1 and bal(8) == b8)
admin.post("/accounts/8/status", {"status": "active"})

# ---------------------------------------------------------------- history, receipts, scope
r = admin.get("/transactions?type=reversal")
check("READ: history filtered by type", r.status_code == 200 and "reversal" in admin.text(r))
other = one("SELECT transaction_id FROM `Transaction` WHERE processed_by=3 LIMIT 1")["transaction_id"]
check("teller cannot open another teller's receipt (403)", teller.get(f"/transactions/{other}").status_code == 403)
check("admin can open any receipt", admin.get(f"/transactions/{other}").status_code == 200)

# ---------------------------------------------------------------- account status / close
r = admin.post(f"/accounts/{acc_id}/status", {"status": "frozen"}, follow=True)
check("freeze account", one("SELECT status FROM Account WHERE account_id=%s", (acc_id,))["status"] == "frozen")
r = teller.post("/transactions/new", {"type": "deposit", "account_id": acc_id, "amount": "10"}, follow=True)
check("frozen account blocks deposits", "not active" in teller.text(r))
check("teller cannot change account status (403)", teller.post(f"/accounts/{acc_id}/status", {"status": "active"}).status_code == 403)
r = admin.post(f"/accounts/{acc_id}/status", {"status": "closed"}, follow=True)
check("frozen account must be reactivated before closing", "Reactivate" in admin.text(r), flashed(r, admin))
admin.post(f"/accounts/{acc_id}/status", {"status": "active"}, follow=True)
r = admin.post(f"/accounts/{acc_id}/status", {"status": "closed"}, follow=True)
row = one("SELECT status, balance FROM Account WHERE account_id=%s", (acc_id,))
check("CLOSE account pays out the balance and sets status=closed (soft delete)", row["status"] == "closed" and row["balance"] == 0, row)
check("closing payout is on the ledger", one("SELECT COUNT(*) n FROM `Transaction` WHERE account_id=%s AND remarks='Closing balance payout'", (acc_id,))["n"] == 1)
check("closed account row still exists", one("SELECT COUNT(*) n FROM Account WHERE account_id=%s", (acc_id,))["n"] == 1)
r = admin.post(f"/accounts/{acc_id}/status", {"status": "active"}, follow=True)
check("closed account cannot be reopened", "cannot be reopened" in admin.text(r))
r = teller.post("/transactions/new", {"type": "deposit", "account_id": acc_id, "amount": "10"}, follow=True)
check("closed account does not accept deposits", one("SELECT balance FROM Account WHERE account_id=%s", (acc_id,))["balance"] == 0)
r = admin.post(f"/clients/{cid}/status")
check("client with no open accounts can now be deactivated", one("SELECT status FROM Client WHERE client_id=%s", (cid,))["status"] == "inactive")

# ---------------------------------------------------------------- users
check("teller cannot open /users (403)", teller.get("/users").status_code == 403)
check("teller cannot open /audit (403)", teller.get("/audit").status_code == 403)
r = admin.post("/users/new", {"full_name": "New Teller", "username": "newteller", "password": "secret123", "role": "teller", "branch_id": 2})
u = one("SELECT user_id, password_hash FROM User_Account WHERE username='newteller'")
check("CREATE user", u is not None)
check("password stored as a hash, not plain text", u["password_hash"] != "secret123" and len(u["password_hash"]) > 40)
r = admin.post("/users/new", {"full_name": "Dup", "username": "newteller", "password": "secret123", "role": "teller", "branch_id": 2})
check("duplicate username rejected", "already taken" in admin.text(r))
r = admin.post("/users/new", {"full_name": "Short", "username": "short", "password": "abc", "role": "teller", "branch_id": 2})
check("short password rejected", one("SELECT COUNT(*) n FROM User_Account WHERE username='short'")["n"] == 0)
check("READ: user list", "newteller" in admin.text(admin.get("/users")))
r = admin.post(f"/users/{u['user_id']}/edit", {"full_name": "Renamed Teller", "role": "teller", "branch_id": 1, "password": "newpass123"})
check("UPDATE user + reset password", one("SELECT full_name FROM User_Account WHERE user_id=%s", (u["user_id"],))["full_name"] == "Renamed Teller")
nt = Client()
check("new password works for login", nt.login("newteller", "newpass123").status_code == 302)
admin.post(f"/users/{u['user_id']}/status")
check("DEACTIVATE user (is_active=0, row kept)", one("SELECT is_active FROM User_Account WHERE user_id=%s", (u["user_id"],))["is_active"] == 0)
check("deactivated user cannot log in", "deactivated" in Client().text(Client().login("newteller", "newpass123")))
r = admin.post("/users/1/status")
check("admin cannot deactivate self", one("SELECT is_active FROM User_Account WHERE user_id=1")["is_active"] == 1)

# ---------------------------------------------------------------- audit and reports
r = admin.get("/audit?action=STATUS_CHANGE")
check("READ: audit log filter", r.status_code == 200 and "STATUS_CHANGE" in admin.text(r))
check("every transaction has an audit entry", one("SELECT COUNT(*) n FROM `Transaction` t WHERE NOT EXISTS (SELECT 1 FROM Audit_Log l WHERE l.table_name='Transaction' AND l.record_id=t.transaction_id)")["n"] == 0)
try:
    sql("DELETE FROM Audit_Log LIMIT 1")
    check("audit log cannot be deleted", False)
except pymysql.MySQLError:
    check("audit log cannot be deleted", True)
for path in ["/", "/reports", "/reports/daily", "/reports/accounts", "/reports/clients", "/accounts", "/clients", "/transactions", "/transactions/new", "/transfers/new", "/accounts/new", "/clients/new"]:
    check(f"page {path} loads for admin", admin.get(path).status_code == 200)
for path in ["/reports/daily", "/reports/accounts", "/reports/clients", "/"]:
    check(f"page {path} loads for teller", teller.get(path).status_code == 200)

# ---------------------------------------------------------------- money integrity
mismatch = one("""SELECT COUNT(*) n FROM Account a
                   WHERE a.balance <> COALESCE((SELECT SUM(CASE WHEN t.txn_type IN ('deposit','transfer_in') THEN t.amount
                                                                WHEN t.txn_type='reversal' AND o.txn_type='withdrawal' THEN t.amount
                                                                ELSE -t.amount END)
                                                  FROM `Transaction` t LEFT JOIN `Transaction` o ON o.transaction_id=t.reverses_txn_id
                                                 WHERE t.account_id=a.account_id),0)""")
check("every balance equals the sum of its ledger entries", mismatch["n"] == 0, mismatch)

failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
