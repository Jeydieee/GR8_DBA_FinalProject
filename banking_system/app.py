"""Banking System - Flask front-end for the MariaDB/MySQL database in schema.sql."""
import os
import secrets
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

import pymysql
import pymysql.cursors
from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-me-in-production")

DB = dict(
    host=os.environ.get("DB_HOST", "127.0.0.1"),
    port=int(os.environ.get("DB_PORT", 3306)),
    user=os.environ.get("DB_USER", "root"),
    password=os.environ.get("DB_PASSWORD", ""),
    database=os.environ.get("DB_NAME", "banking_system"),
    charset="utf8mb4",
    cursorclass=pymysql.cursors.DictCursor,
    autocommit=False,
)

ID_TYPES = ["PhilSys", "Passport", "Driver License", "UMID", "Postal ID", "Voter ID"]
MAX_ROWS = 200


# ---------------------------------------------------------------- database
def db():
    if "db" not in g:
        g.db = pymysql.connect(**DB)
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.rollback()          # anything not committed is discarded
        conn.close()


def query(sql, args=None, one=False):
    with db().cursor() as cur:
        cur.execute(sql, args or ())
        return cur.fetchone() if one else cur.fetchall()


def execute(sql, args=None):
    with db().cursor() as cur:
        cur.execute(sql, args or ())
        return cur.lastrowid


def call(proc, *args, out=True):
    """Call a stored procedure. With out=True its last parameter is an OUT value, which is returned."""
    marks = ",".join(["%s"] * len(args))
    tail = (",@out" if args else "@out") if out else ""
    with db().cursor() as cur:
        cur.execute(f"CALL {proc}({marks}{tail})", args)
        if not out:
            return None
        cur.execute("SELECT @out AS v")
        return cur.fetchone()["v"]


def audit(table, record_id, action, old=None, new=None):
    execute(
        "INSERT INTO Audit_Log (user_id, table_name, record_id, action, old_value, new_value) "
        "VALUES (%s,%s,%s,%s,%s,%s)",
        (session["uid"], table, record_id, action, old, new),
    )


def db_message(err):
    """Turn a database error into a message safe to show the user."""
    code = err.args[0] if err.args else 0
    if code == 1644:                      # SIGNAL from our procedures and triggers
        return err.args[1]
    if code == 1062:
        return "That value already exists (duplicate)."
    if code in (4025, 3819):
        return "A value is outside the allowed range."
    app.logger.exception(err)
    return "A database error occurred. Nothing was saved."


# ---------------------------------------------------------------- auth helpers
def login_required(view):
    @wraps(view)
    def wrapper(*a, **kw):
        if "uid" not in session:
            return redirect(url_for("login", next=request.path))
        return view(*a, **kw)
    return wrapper


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapper(*a, **kw):
        if session.get("role") != "admin":
            abort(403)
        return view(*a, **kw)
    return wrapper


def is_admin():
    return session.get("role") == "admin"


def own_filter(alias="t"):
    """Tellers only see transactions they processed."""
    if is_admin():
        return "", []
    return f" AND {alias}.processed_by = %s", [session["uid"]]


@app.before_request
def csrf_protect():
    if request.method == "POST":
        token = session.get("csrf")
        if not token or token != request.form.get("csrf_token"):
            abort(400, "Invalid or missing form token. Reload the page and try again.")


@app.context_processor
def inject_globals():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return dict(csrf_token=session["csrf"], is_admin=is_admin(),
                current_user=session.get("name"), current_role=session.get("role"))


@app.template_filter("money")
def money(v):
    return "₱{:,.2f}".format(v or 0)


@app.template_filter("dt")
def fmt_dt(v):
    return v.strftime("%b %d, %Y %I:%M %p") if v else ""


@app.errorhandler(403)
def forbidden(_e):
    return render_template("error.html", code=403, message="You do not have permission to open this page."), 403


@app.errorhandler(404)
def not_found(_e):
    return render_template("error.html", code=404, message="Page not found."), 404


@app.errorhandler(400)
def bad_request(e):
    return render_template("error.html", code=400, message=getattr(e, "description", "Bad request.")), 400


def parse_amount(text):
    try:
        amt = Decimal((text or "").replace(",", "").strip()).quantize(Decimal("0.01"))
    except (InvalidOperation, AttributeError):
        return None
    return amt if 0 < amt < Decimal("1000000000000") else None


def parse_date(text, default=None):
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- login
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        user = query("SELECT * FROM User_Account WHERE username = %s", (username,), one=True)
        if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
            if not user["is_active"]:
                flash("This account has been deactivated. Contact an administrator.", "error")
            else:
                session.clear()
                session.update(uid=user["user_id"], name=user["full_name"], role=user["role"],
                               branch=user["branch_id"], csrf=secrets.token_hex(16))
                audit("User_Account", user["user_id"], "LOGIN", new=request.remote_addr)
                db().commit()
                nxt = request.args.get("next", "")
                return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("dashboard"))
        else:
            flash("Invalid username or password.", "error")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------------------------------------------------------- dashboard
@app.route("/")
@login_required
def dashboard():
    own_sql, own_args = own_filter("t")
    stats = query(
        """SELECT
             (SELECT COUNT(*) FROM Client  WHERE status = 'active')                AS clients,
             (SELECT COUNT(*) FROM Account WHERE status = 'active')                AS accounts,
             (SELECT COALESCE(SUM(balance),0) FROM Account WHERE status <> 'closed') AS deposits""",
        one=True)
    today = query(
        f"""SELECT COUNT(*) AS n, COALESCE(SUM(t.amount),0) AS volume
              FROM `Transaction` t
             WHERE t.txn_timestamp >= CURDATE() AND t.txn_timestamp < CURDATE() + INTERVAL 1 DAY {own_sql}""",
        own_args, one=True)
    recent = query(
        f"""SELECT t.transaction_id, t.txn_type, t.amount, t.txn_timestamp, a.account_no
              FROM `Transaction` t JOIN Account a ON a.account_id = t.account_id
             WHERE 1=1 {own_sql}
             ORDER BY t.transaction_id DESC LIMIT 8""", own_args)
    return render_template("dashboard.html", stats=stats, today=today, recent=recent)


# ---------------------------------------------------------------- clients
def client_form_data():
    f = request.form
    data = {k: f.get(k, "").strip() for k in
            ("first_name", "last_name", "birth_date", "address", "phone", "email", "id_type", "id_number")}
    errors = []
    if not data["first_name"] or not data["last_name"]:
        errors.append("First and last name are required.")
    bd = parse_date(data["birth_date"])
    if not bd or bd >= date.today():
        errors.append("Enter a valid birth date in the past.")
    if bool(data["id_type"]) != bool(data["id_number"]):
        errors.append("Provide both the ID type and the ID number, or neither.")
    if data["phone"] and not data["phone"].replace("+", "").replace("-", "").replace(" ", "").isdigit():
        errors.append("Phone may contain only digits, spaces, + and -.")
    if data["email"] and "@" not in data["email"]:
        errors.append("Enter a valid email address.")
    for k in ("address", "phone", "email", "id_type", "id_number"):
        data[k] = data[k] or None
    return data, errors


@app.route("/clients")
@login_required
def clients():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    sql = """SELECT c.*, COUNT(h.account_id) AS n_accounts
               FROM Client c LEFT JOIN Account_Holder h ON h.client_id = c.client_id
              WHERE 1=1"""
    args = []
    if q:
        sql += " AND (c.first_name LIKE %s OR c.last_name LIKE %s OR CONCAT(c.first_name,' ',c.last_name) LIKE %s OR c.id_number LIKE %s OR c.email LIKE %s)"
        args += [f"%{q}%"] * 5
    if status in ("active", "inactive"):
        sql += " AND c.status = %s"
        args.append(status)
    sql += f" GROUP BY c.client_id ORDER BY c.last_name, c.first_name LIMIT {MAX_ROWS}"
    return render_template("clients.html", rows=query(sql, args), q=q, status=status)


@app.route("/clients/new", methods=["GET", "POST"])
@login_required
def client_new():
    data = {}
    if request.method == "POST":
        data, errors = client_form_data()
        if not errors:
            try:
                cid = execute(
                    """INSERT INTO Client (first_name,last_name,birth_date,address,phone,email,id_type,id_number)
                       VALUES (%(first_name)s,%(last_name)s,%(birth_date)s,%(address)s,%(phone)s,%(email)s,%(id_type)s,%(id_number)s)""",
                    data)
                audit("Client", cid, "INSERT", new=f"{data['first_name']} {data['last_name']}")
                db().commit()
                flash("Client registered.", "ok")
                return redirect(url_for("client_detail", client_id=cid))
            except pymysql.MySQLError as e:
                db().rollback()
                errors.append("A client with that ID type and number already exists." if e.args[0] == 1062 else db_message(e))
        for m in errors:
            flash(m, "error")
    return render_template("client_form.html", c=data, id_types=ID_TYPES, mode="new")


@app.route("/clients/<int:client_id>")
@login_required
def client_detail(client_id):
    c = query("SELECT * FROM Client WHERE client_id = %s", (client_id,), one=True) or abort(404)
    accounts = query(
        """SELECT a.account_id, a.account_no, t.name AS type, a.balance, a.status, h.holder_role
             FROM Account_Holder h
             JOIN Account a      ON a.account_id = h.account_id
             JOIN Account_Type t ON t.type_id    = a.type_id
            WHERE h.client_id = %s ORDER BY a.opened_at""", (client_id,))
    return render_template("client_detail.html", c=c, accounts=accounts)


@app.route("/clients/<int:client_id>/edit", methods=["GET", "POST"])
@login_required
def client_edit(client_id):
    c = query("SELECT * FROM Client WHERE client_id = %s", (client_id,), one=True) or abort(404)
    if request.method == "POST":
        data, errors = client_form_data()
        if not errors:
            try:
                execute(
                    """UPDATE Client SET first_name=%(first_name)s, last_name=%(last_name)s, birth_date=%(birth_date)s,
                              address=%(address)s, phone=%(phone)s, email=%(email)s,
                              id_type=%(id_type)s, id_number=%(id_number)s WHERE client_id=%(cid)s""",
                    {**data, "cid": client_id})
                old = f"{c['first_name']} {c['last_name']}, {c['phone']}, {c['email']}, {c['address']}"
                audit("Client", client_id, "UPDATE", old, f"{data['first_name']} {data['last_name']}, {data['phone']}, {data['email']}, {data['address']}")
                db().commit()
                flash("Client details updated.", "ok")
                return redirect(url_for("client_detail", client_id=client_id))
            except pymysql.MySQLError as e:
                db().rollback()
                errors.append("A client with that ID type and number already exists." if e.args[0] == 1062 else db_message(e))
        for m in errors:
            flash(m, "error")
        c = {**c, **data}
    return render_template("client_form.html", c=c, id_types=ID_TYPES, mode="edit")


@app.route("/clients/<int:client_id>/status", methods=["POST"])
@admin_required
def client_status(client_id):
    c = query("SELECT * FROM Client WHERE client_id = %s", (client_id,), one=True) or abort(404)
    new = "inactive" if c["status"] == "active" else "active"
    if new == "inactive":
        open_accts = query(
            """SELECT COUNT(*) AS n FROM Account_Holder h JOIN Account a ON a.account_id = h.account_id
                WHERE h.client_id = %s AND a.status <> 'closed'""", (client_id,), one=True)["n"]
        if open_accts:
            flash("Close this client's accounts before deactivating the client.", "error")
            return redirect(url_for("client_detail", client_id=client_id))
    execute("UPDATE Client SET status = %s WHERE client_id = %s", (new, client_id))
    audit("Client", client_id, "STATUS_CHANGE", c["status"], new)
    db().commit()
    flash(f"Client marked {new}.", "ok")
    return redirect(url_for("client_detail", client_id=client_id))


# ---------------------------------------------------------------- accounts
@app.route("/accounts")
@login_required
def accounts():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    type_id = request.args.get("type", "")
    sql = "SELECT v.* FROM v_account_summary v JOIN Account a ON a.account_id = v.account_id WHERE 1=1"
    args = []
    if q:
        sql += " AND (v.account_no LIKE %s OR v.holders LIKE %s)"
        args += [f"%{q}%"] * 2
    if status in ("active", "frozen", "closed"):
        sql += " AND v.status = %s"
        args.append(status)
    if type_id.isdigit():
        sql += " AND a.type_id = %s"
        args.append(int(type_id))
    sql += f" ORDER BY v.account_id LIMIT {MAX_ROWS}"
    types = query("SELECT type_id, name FROM Account_Type ORDER BY type_id")
    return render_template("accounts.html", rows=query(sql, args), q=q, status=status,
                           type_id=type_id, types=types)


@app.route("/accounts/new", methods=["GET", "POST"])
@login_required
def account_new():
    types = query("SELECT * FROM Account_Type ORDER BY type_id")
    branches = query("SELECT branch_id, name FROM Branch ORDER BY name")
    clients_ = query("SELECT client_id, first_name, last_name, id_number FROM Client WHERE status='active' ORDER BY last_name, first_name")
    form = request.form if request.method == "POST" else {}
    if request.method == "POST":
        try:
            type_id = int(form.get("type_id", ""))
            branch_id = int(form.get("branch_id", ""))
            client_id = int(form.get("client_id", ""))
        except ValueError:
            flash("Choose a client, account type and branch.", "error")
            return render_template("account_new.html", types=types, branches=branches, clients=clients_, form=form)
        initial = None
        if form.get("initial", "").strip():
            initial = parse_amount(form["initial"])
            if initial is None:
                flash("Enter a valid initial deposit.", "error")
                return render_template("account_new.html", types=types, branches=branches, clients=clients_, form=form)
        joint = form.get("joint_id", "")
        try:
            acc_id = call("sp_open_account", type_id, branch_id, client_id, session["uid"])
            if joint.isdigit():
                if int(joint) == client_id:
                    raise pymysql.err.OperationalError(1644, "The joint holder must be a different client.")
                jc = query("SELECT status FROM Client WHERE client_id=%s", (int(joint),), one=True)
                if not jc or jc["status"] != "active":
                    raise pymysql.err.OperationalError(1644, "The joint holder must be an active client.")
                execute("INSERT INTO Account_Holder (account_id, client_id, holder_role) VALUES (%s,%s,'joint')", (acc_id, int(joint)))
                audit("Account_Holder", acc_id, "INSERT", new=f"joint client_id={joint}")
            if initial:
                call("sp_deposit", acc_id, initial, session["uid"], "Opening deposit")
            db().commit()
            flash("Account opened.", "ok")
            return redirect(url_for("account_detail", account_id=acc_id))
        except pymysql.MySQLError as e:
            db().rollback()
            flash(db_message(e), "error")
    return render_template("account_new.html", types=types, branches=branches, clients=clients_, form=form)


@app.route("/accounts/<int:account_id>")
@login_required
def account_detail(account_id):
    a = query(
        """SELECT a.*, t.name AS type_name, t.min_balance, t.interest_rate, t.monthly_fee, b.name AS branch
             FROM Account a JOIN Account_Type t ON t.type_id = a.type_id JOIN Branch b ON b.branch_id = a.branch_id
            WHERE a.account_id = %s""", (account_id,), one=True) or abort(404)
    holders = query(
        """SELECT c.client_id, c.first_name, c.last_name, c.status, h.holder_role
             FROM Account_Holder h JOIN Client c ON c.client_id = h.client_id
            WHERE h.account_id = %s ORDER BY h.holder_role = 'primary' DESC, c.last_name""", (account_id,))
    own_sql, own_args = own_filter("t")
    txns = query(
        f"""SELECT t.transaction_id, t.txn_type, t.amount, t.balance_after, t.reference_no, t.remarks, t.txn_timestamp
              FROM `Transaction` t WHERE t.account_id = %s {own_sql}
             ORDER BY t.transaction_id DESC LIMIT 100""", [account_id] + own_args)
    candidates = query(
        """SELECT client_id, first_name, last_name FROM Client
            WHERE status='active' AND client_id NOT IN (SELECT client_id FROM Account_Holder WHERE account_id=%s)
            ORDER BY last_name, first_name""", (account_id,))
    return render_template("account_detail.html", a=a, holders=holders, txns=txns, candidates=candidates)


@app.route("/accounts/<int:account_id>/holders", methods=["POST"])
@login_required
def account_add_holder(account_id):
    a = query("SELECT status FROM Account WHERE account_id=%s", (account_id,), one=True) or abort(404)
    cid = request.form.get("client_id", "")
    if a["status"] == "closed":
        flash("Cannot add a holder to a closed account.", "error")
    elif cid.isdigit():
        try:
            c = query("SELECT status FROM Client WHERE client_id=%s", (int(cid),), one=True)
            if not c or c["status"] != "active":
                raise pymysql.err.OperationalError(1644, "The joint holder must be an active client.")
            execute("INSERT INTO Account_Holder (account_id, client_id, holder_role) VALUES (%s,%s,'joint')", (account_id, int(cid)))
            audit("Account_Holder", account_id, "INSERT", new=f"joint client_id={cid}")
            db().commit()
            flash("Joint holder added.", "ok")
        except pymysql.MySQLError as e:
            db().rollback()
            flash(db_message(e), "error")
    return redirect(url_for("account_detail", account_id=account_id))


@app.route("/accounts/<int:account_id>/status", methods=["POST"])
@admin_required
def account_status(account_id):
    try:
        call("sp_set_account_status", account_id, request.form.get("status", ""), session["uid"], out=False)
        db().commit()
        flash("Account status updated.", "ok")
    except pymysql.MySQLError as e:
        db().rollback()
        flash(db_message(e), "error")
    return redirect(url_for("account_detail", account_id=account_id))


# ---------------------------------------------------------------- transactions
def active_account_options():
    return query("SELECT account_id, account_no, holders, balance, account_type FROM v_account_summary WHERE status='active' ORDER BY account_no")


@app.route("/transactions/new", methods=["GET", "POST"])
@login_required
def transaction_new():
    kind = request.values.get("type", "deposit")
    if kind not in ("deposit", "withdrawal"):
        kind = "deposit"
    options = active_account_options()
    if request.method == "POST":
        amount = parse_amount(request.form.get("amount"))
        acc = request.form.get("account_id", "")
        if not acc.isdigit() or amount is None:
            flash("Choose an account and enter an amount greater than zero.", "error")
        else:
            try:
                proc = "sp_deposit" if kind == "deposit" else "sp_withdraw"
                txn_id = call(proc, int(acc), amount, session["uid"], request.form.get("remarks", "").strip()[:255] or None)
                db().commit()
                flash(f"{kind.capitalize()} posted.", "ok")
                return redirect(url_for("transaction_detail", txn_id=txn_id))
            except pymysql.MySQLError as e:
                db().rollback()
                flash(db_message(e), "error")
    return render_template("transaction_new.html", kind=kind, options=options,
                           selected=request.values.get("account", request.form.get("account_id", "")),
                           form=request.form)


@app.route("/transactions")
@login_required
def transactions():
    own_sql, args = own_filter("t")
    sql = """SELECT t.transaction_id, t.txn_type, t.amount, t.balance_after, t.reference_no, t.remarks,
                    t.txn_timestamp, a.account_no, u.full_name AS teller
               FROM `Transaction` t
               JOIN Account a      ON a.account_id = t.account_id
               JOIN User_Account u ON u.user_id    = t.processed_by
              WHERE 1=1""" + own_sql
    d_from = parse_date(request.args.get("from"))
    d_to = parse_date(request.args.get("to"))
    ttype = request.args.get("type", "")
    q = request.args.get("q", "").strip()
    if d_from:
        sql += " AND t.txn_timestamp >= %s"
        args.append(d_from)
    if d_to:
        sql += " AND t.txn_timestamp < %s"
        args.append(d_to + timedelta(days=1))
    if ttype in ("deposit", "withdrawal", "transfer_in", "transfer_out", "reversal"):
        sql += " AND t.txn_type = %s"
        args.append(ttype)
    if q:
        sql += " AND (a.account_no LIKE %s OR t.reference_no LIKE %s)"
        args += [f"%{q}%"] * 2
    sql += f" ORDER BY t.transaction_id DESC LIMIT {MAX_ROWS}"
    return render_template("transactions.html", rows=query(sql, args), d_from=request.args.get("from", ""),
                           d_to=request.args.get("to", ""), ttype=ttype, q=q)


@app.route("/transactions/<int:txn_id>")
@login_required
def transaction_detail(txn_id):
    t = query(
        """SELECT t.*, a.account_no, ty.name AS account_type, u.full_name AS teller,
                  (SELECT GROUP_CONCAT(CONCAT(c.first_name,' ',c.last_name) SEPARATOR ', ')
                     FROM Account_Holder h JOIN Client c ON c.client_id = h.client_id
                    WHERE h.account_id = a.account_id) AS holders
             FROM `Transaction` t
             JOIN Account a       ON a.account_id = t.account_id
             JOIN Account_Type ty ON ty.type_id   = a.type_id
             JOIN User_Account u  ON u.user_id    = t.processed_by
            WHERE t.transaction_id = %s""", (txn_id,), one=True) or abort(404)
    if not is_admin() and t["processed_by"] != session["uid"]:
        abort(403)
    transfer = query(
        """SELECT tr.transfer_id, tr.purpose, ao.account_no AS from_acc, ai.account_no AS to_acc
             FROM Transfer tr
             JOIN `Transaction` d ON d.transaction_id = tr.debit_txn_id
             JOIN `Transaction` c ON c.transaction_id = tr.credit_txn_id
             JOIN Account ao ON ao.account_id = d.account_id
             JOIN Account ai ON ai.account_id = c.account_id
            WHERE tr.debit_txn_id = %s OR tr.credit_txn_id = %s""", (txn_id, txn_id), one=True)
    reversal = query("SELECT transaction_id, reference_no FROM `Transaction` WHERE reverses_txn_id = %s", (txn_id,), one=True)
    original = None
    if t["reverses_txn_id"]:
        original = query("SELECT transaction_id, reference_no FROM `Transaction` WHERE transaction_id = %s", (t["reverses_txn_id"],), one=True)
    return render_template("transaction_detail.html", t=t, transfer=transfer, reversal=reversal, original=original)


@app.route("/transactions/<int:txn_id>/reverse", methods=["POST"])
@admin_required
def transaction_reverse(txn_id):
    try:
        new_id = call("sp_reverse", txn_id, session["uid"], request.form.get("remarks", "").strip()[:150])
        db().commit()
        flash("Reversal posted.", "ok")
        return redirect(url_for("transaction_detail", txn_id=new_id))
    except pymysql.MySQLError as e:
        db().rollback()
        flash(db_message(e), "error")
        return redirect(url_for("transaction_detail", txn_id=txn_id))


# ---------------------------------------------------------------- transfers
@app.route("/transfers/new", methods=["GET", "POST"])
@login_required
def transfer_new():
    options = active_account_options()
    if request.method == "POST":
        amount = parse_amount(request.form.get("amount"))
        src, dst = request.form.get("from_id", ""), request.form.get("to_id", "")
        if not (src.isdigit() and dst.isdigit()) or amount is None:
            flash("Choose both accounts and enter an amount greater than zero.", "error")
        else:
            try:
                tid = call("sp_transfer", int(src), int(dst), amount, session["uid"],
                           request.form.get("purpose", "").strip()[:255] or None)
                debit = query("SELECT debit_txn_id FROM Transfer WHERE transfer_id=%s", (tid,), one=True)["debit_txn_id"]
                db().commit()
                flash("Transfer completed.", "ok")
                return redirect(url_for("transaction_detail", txn_id=debit))
            except pymysql.MySQLError as e:
                db().rollback()
                flash(db_message(e), "error")
    return render_template("transfer_new.html", options=options, form=request.form)


@app.route("/transfers")
@login_required
def transfers():
    own_sql, args = own_filter("d")
    rows = query(
        f"""SELECT tr.transfer_id, tr.purpose, d.transaction_id AS debit_id, d.amount, d.txn_timestamp,
                   ao.account_no AS from_acc, ai.account_no AS to_acc, u.full_name AS teller
              FROM Transfer tr
              JOIN `Transaction` d ON d.transaction_id = tr.debit_txn_id
              JOIN `Transaction` c ON c.transaction_id = tr.credit_txn_id
              JOIN Account ao ON ao.account_id = d.account_id
              JOIN Account ai ON ai.account_id = c.account_id
              JOIN User_Account u ON u.user_id = d.processed_by
             WHERE 1=1 {own_sql}
             ORDER BY tr.transfer_id DESC LIMIT {MAX_ROWS}""", args)
    return render_template("transfers.html", rows=rows)


# ---------------------------------------------------------------- users (admin)
def user_form_errors(f, need_password):
    errors = []
    if not f.get("full_name", "").strip():
        errors.append("Full name is required.")
    if need_password and len(f.get("password", "")) < 8:
        errors.append("Password must be at least 8 characters.")
    if f.get("role") not in ("admin", "teller"):
        errors.append("Choose a role.")
    if not f.get("branch_id", "").isdigit():
        errors.append("Choose a branch.")
    return errors


@app.route("/users")
@admin_required
def users():
    rows = query("""SELECT u.*, b.name AS branch FROM User_Account u
                      JOIN Branch b ON b.branch_id = u.branch_id ORDER BY u.user_id""")
    return render_template("users.html", rows=rows)


@app.route("/users/new", methods=["GET", "POST"])
@admin_required
def user_new():
    branches = query("SELECT branch_id, name FROM Branch ORDER BY name")
    f = request.form
    if request.method == "POST":
        errors = user_form_errors(f, True)
        if not f.get("username", "").strip():
            errors.append("Username is required.")
        if not errors:
            try:
                uid = execute(
                    "INSERT INTO User_Account (branch_id, full_name, username, password_hash, role) VALUES (%s,%s,%s,%s,%s)",
                    (int(f["branch_id"]), f["full_name"].strip(), f["username"].strip(),
                     generate_password_hash(f["password"]), f["role"]))
                audit("User_Account", uid, "INSERT", new=f"{f['username'].strip()} ({f['role']})")
                db().commit()
                flash("User added.", "ok")
                return redirect(url_for("users"))
            except pymysql.MySQLError as e:
                db().rollback()
                errors.append("That username is already taken." if e.args[0] == 1062 else db_message(e))
        for m in errors:
            flash(m, "error")
    return render_template("user_form.html", u=f, branches=branches, mode="new")


@app.route("/users/<int:user_id>/edit", methods=["GET", "POST"])
@admin_required
def user_edit(user_id):
    u = query("SELECT * FROM User_Account WHERE user_id=%s", (user_id,), one=True) or abort(404)
    branches = query("SELECT branch_id, name FROM Branch ORDER BY name")
    if request.method == "POST":
        f = request.form
        errors = user_form_errors(f, False)
        if f.get("password") and len(f["password"]) < 8:
            errors.append("New password must be at least 8 characters.")
        if user_id == session["uid"] and f.get("role") != "admin":
            errors.append("You cannot remove your own admin role.")
        if not errors:
            execute("UPDATE User_Account SET full_name=%s, role=%s, branch_id=%s WHERE user_id=%s",
                    (f["full_name"].strip(), f["role"], int(f["branch_id"]), user_id))
            note = f"{u['full_name']}/{u['role']} -> {f['full_name'].strip()}/{f['role']}"
            if f.get("password"):
                execute("UPDATE User_Account SET password_hash=%s WHERE user_id=%s",
                        (generate_password_hash(f["password"]), user_id))
                note += " (password reset)"
            audit("User_Account", user_id, "UPDATE", new=note)
            db().commit()
            flash("User updated.", "ok")
            return redirect(url_for("users"))
        for m in errors:
            flash(m, "error")
        u = {**u, **f}
    return render_template("user_form.html", u=u, branches=branches, mode="edit")


@app.route("/users/<int:user_id>/status", methods=["POST"])
@admin_required
def user_status(user_id):
    u = query("SELECT * FROM User_Account WHERE user_id=%s", (user_id,), one=True) or abort(404)
    if user_id == session["uid"]:
        flash("You cannot deactivate your own account.", "error")
    else:
        new = 0 if u["is_active"] else 1
        execute("UPDATE User_Account SET is_active=%s WHERE user_id=%s", (new, user_id))
        audit("User_Account", user_id, "STATUS_CHANGE", "active" if u["is_active"] else "inactive",
              "active" if new else "inactive")
        db().commit()
        flash("User " + ("activated." if new else "deactivated."), "ok")
    return redirect(url_for("users"))


# ---------------------------------------------------------------- audit log (admin)
@app.route("/audit")
@admin_required
def audit_log():
    sql = """SELECT l.*, u.username FROM Audit_Log l JOIN User_Account u ON u.user_id = l.user_id WHERE 1=1"""
    args = []
    action = request.args.get("action", "")
    table = request.args.get("table", "")
    if action:
        sql += " AND l.action = %s"
        args.append(action)
    if table:
        sql += " AND l.table_name = %s"
        args.append(table)
    sql += f" ORDER BY l.log_id DESC LIMIT {MAX_ROWS}"
    actions = [r["action"] for r in query("SELECT DISTINCT action FROM Audit_Log ORDER BY action")]
    tables = [r["table_name"] for r in query("SELECT DISTINCT table_name FROM Audit_Log ORDER BY table_name")]
    return render_template("audit.html", rows=query(sql, args), actions=actions, tables=tables,
                           action=action, table=table)


# ---------------------------------------------------------------- reports
@app.route("/reports")
@login_required
def reports():
    return render_template("reports.html")


@app.route("/reports/daily")
@login_required
def report_daily():
    day = parse_date(request.args.get("date"), date.today())
    own_sql, own_args = own_filter("t")
    rng = [day, day + timedelta(days=1)]
    summary = query(
        f"""SELECT t.txn_type, COUNT(*) AS n, SUM(t.amount) AS total
              FROM `Transaction` t
             WHERE t.txn_timestamp >= %s AND t.txn_timestamp < %s {own_sql}
             GROUP BY t.txn_type ORDER BY t.txn_type""", rng + own_args)
    detail = query(
        f"""SELECT t.transaction_id, t.txn_timestamp, t.txn_type, t.amount, t.reference_no, a.account_no, u.full_name AS teller
              FROM `Transaction` t
              JOIN Account a ON a.account_id = t.account_id
              JOIN User_Account u ON u.user_id = t.processed_by
             WHERE t.txn_timestamp >= %s AND t.txn_timestamp < %s {own_sql}
             ORDER BY t.txn_timestamp, t.transaction_id""", rng + own_args)
    return render_template("report_daily.html", day=day, summary=summary, detail=detail)


@app.route("/reports/accounts")
@login_required
def report_accounts():
    by_type = query(
        """SELECT t.name AS account_type, COUNT(*) AS n, SUM(a.balance) AS total, AVG(a.balance) AS average
             FROM Account a JOIN Account_Type t ON t.type_id = a.type_id
            WHERE a.status <> 'closed' GROUP BY t.type_id, t.name ORDER BY total DESC""")
    by_branch = query(
        """SELECT b.name AS branch, COUNT(*) AS n, SUM(a.balance) AS total
             FROM Account a JOIN Branch b ON b.branch_id = a.branch_id
            WHERE a.status <> 'closed' GROUP BY b.branch_id, b.name ORDER BY total DESC""")
    rows = query("SELECT * FROM v_account_summary ORDER BY account_no")
    return render_template("report_accounts.html", by_type=by_type, by_branch=by_branch, rows=rows)


@app.route("/reports/clients")
@login_required
def report_clients():
    rows = query(
        """SELECT c.client_id, c.first_name, c.last_name, c.phone, c.email, c.status,
                  COUNT(a.account_id) AS n_accounts, COALESCE(SUM(a.balance),0) AS total_balance
             FROM Client c
             LEFT JOIN Account_Holder h ON h.client_id = c.client_id
             LEFT JOIN Account a        ON a.account_id = h.account_id AND a.status <> 'closed'
            GROUP BY c.client_id ORDER BY c.last_name, c.first_name""")
    return render_template("report_clients.html", rows=rows)


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", host="127.0.0.1", port=5000)
