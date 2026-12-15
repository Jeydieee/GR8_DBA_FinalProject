"""Creates the banking_system database, loads schema.sql and sample data.

Usage:  python setup_db.py            (creates the database, fails if it already exists)
        python setup_db.py --reset    (drops and recreates it)

Connection settings come from the environment (defaults suit XAMPP / a local MariaDB):
    DB_HOST=127.0.0.1  DB_PORT=3306  DB_USER=root  DB_PASSWORD=  DB_NAME=banking_system
"""
import os
import sys
from pathlib import Path

import pymysql
from werkzeug.security import generate_password_hash

HERE = Path(__file__).parent
DB_NAME = os.environ.get("DB_NAME", "banking_system")


def connect(database=None):
    return pymysql.connect(
        host=os.environ.get("DB_HOST", "127.0.0.1"),
        port=int(os.environ.get("DB_PORT", 3306)),
        user=os.environ.get("DB_USER", "root"),
        password=os.environ.get("DB_PASSWORD", ""),
        database=database,
        charset="utf8mb4",
        autocommit=False,
    )


def split_statements(sql):
    """Split a script that uses mysql-client style DELIMITER lines."""
    delimiter, buf, out = ";", [], []
    for line in sql.splitlines():
        stripped = line.strip()
        if stripped.upper().startswith("DELIMITER "):
            delimiter = stripped.split(None, 1)[1]
            continue
        if not stripped or stripped.startswith("--"):
            continue
        buf.append(line)
        if stripped.endswith(delimiter):
            stmt = "\n".join(buf).rstrip()
            out.append(stmt[: -len(delimiter)].rstrip())
            buf = []
    return out


def run_script(conn, path):
    with conn.cursor() as cur:
        for stmt in split_statements(path.read_text(encoding="utf8")):
            cur.execute(stmt)
    conn.commit()


def main():
    reset = "--reset" in sys.argv
    conn = connect()
    with conn.cursor() as cur:
        cur.execute("SHOW DATABASES LIKE %s", (DB_NAME,))
        if cur.fetchone():
            if not reset:
                sys.exit(f"Database '{DB_NAME}' already exists. Use --reset to rebuild it.")
            cur.execute(f"DROP DATABASE `{DB_NAME}`")
        cur.execute(f"CREATE DATABASE `{DB_NAME}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
    conn.commit()
    conn.close()

    conn = connect(DB_NAME)
    print("Creating tables, triggers, procedures and views ...")
    run_script(conn, HERE / "schema.sql")
    seed(conn)
    conn.close()
    print("Done. Log in with admin / admin123 or teller / teller123.")


def seed(conn):
    print("Loading sample data ...")
    cur = conn.cursor()
    cur.executemany(
        "INSERT INTO Branch (name, address, contact_no) VALUES (%s,%s,%s)",
        [
            ("Main Branch - Manila", "123 Rizal Avenue, Manila", "02-8123-4567"),
            ("Quezon City Branch", "45 Commonwealth Avenue, Quezon City", "02-8765-4321"),
        ],
    )
    cur.executemany(
        "INSERT INTO Account_Type (name, interest_rate, min_balance, monthly_fee) VALUES (%s,%s,%s,%s)",
        [
            ("savings", 0.25, 500, 0),
            ("checking", 0.00, 2000, 100),
            ("time deposit", 3.50, 10000, 0),
        ],
    )
    cur.executemany(
        "INSERT INTO User_Account (branch_id, full_name, username, password_hash, role) VALUES (%s,%s,%s,%s,%s)",
        [
            (1, "Maria Santos", "admin", generate_password_hash("admin123"), "admin"),
            (1, "Joshua Reyes", "teller", generate_password_hash("teller123"), "teller"),
            (2, "Ana Dela Cruz", "teller2", generate_password_hash("teller123"), "teller"),
        ],
    )
    clients = [
        ("Juan", "Dela Cruz", "1990-03-14", "12 Mabini St, Manila", "09171234567", "juan.delacruz@mail.com", "PhilSys", "1234-5678-9012"),
        ("Maria", "Clara", "1992-07-21", "88 Taft Ave, Manila", "09181234567", "maria.clara@mail.com", "Passport", "P1234567A"),
        ("Jose", "Rizal", "1985-06-19", "5 Calamba Rd, Laguna", "09191234567", "jose.rizal@mail.com", "PhilSys", "2222-3333-4444"),
        ("Andres", "Bonifacio", "1988-11-30", "77 Tondo St, Manila", "09201234567", "andres.b@mail.com", "Driver License", "N01-23-456789"),
        ("Gabriela", "Silang", "1995-03-19", "9 Vigan St, Ilocos Sur", "09211234567", "gabriela.s@mail.com", "PhilSys", "5555-6666-7777"),
        ("Emilio", "Aguinaldo", "1979-03-22", "3 Kawit Rd, Cavite", "09221234567", "emilio.a@mail.com", "Passport", "P7654321B"),
        ("Melchora", "Aquino", "1983-01-06", "21 Banlat Rd, Quezon City", "09231234567", "melchora.a@mail.com", "PhilSys", "8888-9999-0000"),
        ("Apolinario", "Mabini", "1991-07-23", "14 Tanauan St, Batangas", "09241234567", "apolinario.m@mail.com", "Driver License", "D02-34-567890"),
    ]
    cur.executemany(
        "INSERT INTO Client (first_name,last_name,birth_date,address,phone,email,id_type,id_number) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
        clients,
    )
    conn.commit()

    def call(proc, *args):
        n = len(args)
        cur.execute(f"CALL {proc}({','.join(['%s'] * n)}, @out)", args)
        cur.execute("SELECT @out")
        return cur.fetchone()[0]

    # (type_id, branch_id, primary client)
    accounts = [(1, 1, 1), (2, 1, 1), (1, 1, 2), (3, 2, 3), (1, 2, 4), (2, 2, 5), (1, 1, 6), (1, 2, 7)]
    acc_ids = [call("sp_open_account", t, b, c, 1) for t, b, c in accounts]
    # Joint account: Maria Clara also holds account 1's savings with Juan; Melchora joins account 7
    cur.execute("INSERT INTO Account_Holder (account_id, client_id, holder_role) VALUES (%s,%s,'joint')", (acc_ids[0], 2))
    cur.execute("INSERT INTO Account_Holder (account_id, client_id, holder_role) VALUES (%s,%s,'joint')", (acc_ids[6], 8))
    conn.commit()

    teller, teller2 = 2, 3
    for acc, amt, user, note in [
        (acc_ids[0], 25000, teller, "Opening deposit"),
        (acc_ids[1], 15000, teller, "Opening deposit"),
        (acc_ids[2], 8000, teller, "Opening deposit"),
        (acc_ids[3], 100000, teller2, "Opening deposit"),
        (acc_ids[4], 5000, teller2, "Opening deposit"),
        (acc_ids[5], 12000, teller2, "Opening deposit"),
        (acc_ids[6], 30000, teller, "Opening deposit"),
        (acc_ids[7], 3000, teller2, "Opening deposit"),
    ]:
        call("sp_deposit", acc, amt, user, note)
    call("sp_withdraw", acc_ids[0], 2500, teller, "Cash withdrawal")
    call("sp_withdraw", acc_ids[1], 1200, teller, "Cash withdrawal")
    call("sp_deposit", acc_ids[2], 1500.50, teller, "Salary deposit")
    call("sp_transfer", acc_ids[0], acc_ids[2], 3000, teller, "Rent payment")
    call("sp_transfer", acc_ids[6], acc_ids[4], 5000, teller2, "Family support")
    # An erroneous deposit corrected with a reversal
    bad = call("sp_deposit", acc_ids[4], 900, teller2, "Deposit entered in error")
    call("sp_reverse", bad, 1, "Teller keyed wrong account")
    conn.commit()
    cur.execute(
        "INSERT INTO Audit_Log (user_id, table_name, record_id, action, new_value) VALUES (1,'User_Account',1,'LOGIN','Initial setup')"
    )
    conn.commit()


if __name__ == "__main__":
    main()
