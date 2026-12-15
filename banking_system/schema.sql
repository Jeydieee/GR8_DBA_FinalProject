-- ============================================================
-- Banking System: schema, triggers, views and stored procedures
-- Target DBMS: MariaDB 10.5+ / MySQL 8.0+
-- Run through setup_db.py (it understands the DELIMITER lines).
-- ============================================================

-- ---------- TABLES ----------

CREATE TABLE Branch (
    branch_id   INT          NOT NULL AUTO_INCREMENT,
    name        VARCHAR(100) NOT NULL,
    address     VARCHAR(255),
    contact_no  VARCHAR(20),
    PRIMARY KEY (branch_id)
);

CREATE TABLE User_Account (
    user_id        INT          NOT NULL AUTO_INCREMENT,
    branch_id      INT          NOT NULL,
    full_name      VARCHAR(100) NOT NULL,
    username       VARCHAR(50)  NOT NULL,
    password_hash  VARCHAR(255) NOT NULL,
    role           ENUM('admin','teller') NOT NULL,
    is_active      BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id),
    UNIQUE KEY uq_user_username (username),
    CONSTRAINT fk_user_branch FOREIGN KEY (branch_id) REFERENCES Branch (branch_id)
);

CREATE TABLE Client (
    client_id   INT          NOT NULL AUTO_INCREMENT,
    first_name  VARCHAR(50)  NOT NULL,
    last_name   VARCHAR(50)  NOT NULL,
    birth_date  DATE         NOT NULL,
    address     VARCHAR(255),
    phone       VARCHAR(15),
    email       VARCHAR(50),
    id_type     VARCHAR(30),
    id_number   VARCHAR(50),
    status      ENUM('active','inactive') NOT NULL DEFAULT 'active',
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (client_id),
    UNIQUE KEY uq_client_id_doc (id_type, id_number),
    KEY idx_client_name (last_name, first_name)
);

CREATE TABLE Account_Type (
    type_id        INT           NOT NULL AUTO_INCREMENT,
    name           VARCHAR(30)   NOT NULL,
    interest_rate  DECIMAL(5,2)  NOT NULL DEFAULT 0,
    min_balance    DECIMAL(15,2) NOT NULL DEFAULT 0,
    monthly_fee    DECIMAL(15,2) NOT NULL DEFAULT 0,
    PRIMARY KEY (type_id),
    UNIQUE KEY uq_type_name (name),
    CONSTRAINT ck_type_min CHECK (min_balance >= 0),
    CONSTRAINT ck_type_fee CHECK (monthly_fee >= 0)
);

CREATE TABLE Account (
    account_id  INT           NOT NULL AUTO_INCREMENT,
    account_no  VARCHAR(20)   NOT NULL,
    type_id     INT           NOT NULL,
    branch_id   INT           NOT NULL,
    balance     DECIMAL(15,2) NOT NULL DEFAULT 0,
    status      ENUM('active','frozen','closed') NOT NULL DEFAULT 'active',
    opened_at   TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (account_id),
    UNIQUE KEY uq_account_no (account_no),
    CONSTRAINT ck_account_balance CHECK (balance >= 0),
    CONSTRAINT fk_account_type   FOREIGN KEY (type_id)   REFERENCES Account_Type (type_id),
    CONSTRAINT fk_account_branch FOREIGN KEY (branch_id) REFERENCES Branch (branch_id)
);

-- Junction table: Client many-to-many Account
CREATE TABLE Account_Holder (
    account_id   INT NOT NULL,
    client_id    INT NOT NULL,
    holder_role  ENUM('primary','joint') NOT NULL,
    PRIMARY KEY (account_id, client_id),
    KEY idx_holder_client (client_id),
    CONSTRAINT fk_holder_account FOREIGN KEY (account_id) REFERENCES Account (account_id),
    CONSTRAINT fk_holder_client  FOREIGN KEY (client_id)  REFERENCES Client (client_id)
);

CREATE TABLE `Transaction` (
    transaction_id   INT           NOT NULL AUTO_INCREMENT,
    account_id       INT           NOT NULL,
    txn_type         ENUM('deposit','withdrawal','transfer_in','transfer_out','reversal') NOT NULL,
    amount           DECIMAL(15,2) NOT NULL,
    balance_after    DECIMAL(15,2) NOT NULL,
    reference_no     VARCHAR(30)   NOT NULL,
    reverses_txn_id  INT           NULL,
    remarks          VARCHAR(255),
    processed_by     INT           NOT NULL,
    txn_timestamp    TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (transaction_id),
    UNIQUE KEY uq_txn_reference (reference_no),
    UNIQUE KEY uq_txn_reverses (reverses_txn_id),
    KEY idx_txn_account_time (account_id, txn_timestamp),
    KEY idx_txn_time (txn_timestamp),
    KEY idx_txn_user (processed_by),
    CONSTRAINT ck_txn_amount CHECK (amount > 0),
    CONSTRAINT fk_txn_account  FOREIGN KEY (account_id)      REFERENCES Account (account_id),
    CONSTRAINT fk_txn_reverses FOREIGN KEY (reverses_txn_id) REFERENCES `Transaction` (transaction_id),
    CONSTRAINT fk_txn_user     FOREIGN KEY (processed_by)    REFERENCES User_Account (user_id)
);

CREATE TABLE Transfer (
    transfer_id    INT          NOT NULL AUTO_INCREMENT,
    debit_txn_id   INT          NOT NULL,
    credit_txn_id  INT          NOT NULL,
    purpose        VARCHAR(255),
    PRIMARY KEY (transfer_id),
    UNIQUE KEY uq_transfer_debit  (debit_txn_id),
    UNIQUE KEY uq_transfer_credit (credit_txn_id),
    CONSTRAINT fk_transfer_debit  FOREIGN KEY (debit_txn_id)  REFERENCES `Transaction` (transaction_id),
    CONSTRAINT fk_transfer_credit FOREIGN KEY (credit_txn_id) REFERENCES `Transaction` (transaction_id)
);

CREATE TABLE Audit_Log (
    log_id      INT          NOT NULL AUTO_INCREMENT,
    user_id     INT          NOT NULL,
    table_name  VARCHAR(50),
    record_id   INT,
    action      VARCHAR(20)  NOT NULL,
    old_value   TEXT,
    new_value   TEXT,
    logged_at   TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (log_id),
    KEY idx_audit_user (user_id),
    KEY idx_audit_time (logged_at),
    CONSTRAINT fk_audit_user FOREIGN KEY (user_id) REFERENCES User_Account (user_id)
);

-- ---------- TRIGGERS ----------

DELIMITER $$

-- Financial records are never edited or deleted.
CREATE TRIGGER trg_txn_no_update BEFORE UPDATE ON `Transaction` FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Transactions cannot be edited. Use a reversal entry.';
END$$

CREATE TRIGGER trg_txn_no_delete BEFORE DELETE ON `Transaction` FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Transactions cannot be deleted. Use a reversal entry.';
END$$

CREATE TRIGGER trg_transfer_no_update BEFORE UPDATE ON Transfer FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Transfers cannot be edited.';
END$$

CREATE TRIGGER trg_transfer_no_delete BEFORE DELETE ON Transfer FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Transfers cannot be deleted.';
END$$

CREATE TRIGGER trg_audit_no_update BEFORE UPDATE ON Audit_Log FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Audit log entries cannot be edited.';
END$$

CREATE TRIGGER trg_audit_no_delete BEFORE DELETE ON Audit_Log FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Audit log entries cannot be deleted.';
END$$

-- A transfer links one transfer_out row to one transfer_in row on different accounts.
CREATE TRIGGER trg_transfer_validate BEFORE INSERT ON Transfer FOR EACH ROW
BEGIN
    DECLARE v_acc_out INT;
    DECLARE v_acc_in  INT;
    DECLARE v_type_out VARCHAR(20);
    DECLARE v_type_in  VARCHAR(20);

    SELECT account_id, txn_type INTO v_acc_out, v_type_out
      FROM `Transaction` WHERE transaction_id = NEW.debit_txn_id;
    SELECT account_id, txn_type INTO v_acc_in, v_type_in
      FROM `Transaction` WHERE transaction_id = NEW.credit_txn_id;

    IF v_type_out <> 'transfer_out' OR v_type_in <> 'transfer_in' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Transfer must link a transfer_out row to a transfer_in row.';
    END IF;
    IF v_acc_out = v_acc_in THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Transfer debit and credit must be on different accounts.';
    END IF;
END$$

-- Exactly one primary holder per account.
CREATE TRIGGER trg_holder_one_primary BEFORE INSERT ON Account_Holder FOR EACH ROW
BEGIN
    IF NEW.holder_role = 'primary'
       AND EXISTS (SELECT 1 FROM Account_Holder
                    WHERE account_id = NEW.account_id AND holder_role = 'primary') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This account already has a primary holder.';
    END IF;
END$$

CREATE TRIGGER trg_holder_keep_primary BEFORE DELETE ON Account_Holder FOR EACH ROW
BEGIN
    IF OLD.holder_role = 'primary' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The primary holder of an account cannot be removed.';
    END IF;
END$$

-- ---------- STORED PROCEDURES ----------
-- They run inside the caller's transaction (the app turns autocommit off),
-- so a failed step rolls back the whole operation.

-- Internal: posts one ledger entry and updates the balance.
-- p_direction 'C' = credit (money in), 'D' = debit (money out).
-- p_check_min = 1 enforces the account type's minimum balance.
CREATE PROCEDURE sp_post_entry(
    IN  p_account_id INT,
    IN  p_type       VARCHAR(20),
    IN  p_direction  CHAR(1),
    IN  p_amount     DECIMAL(15,2),
    IN  p_user       INT,
    IN  p_remarks    VARCHAR(255),
    IN  p_reverses   INT,
    IN  p_check_min  TINYINT,
    OUT p_txn_id     INT)
BEGIN
    DECLARE v_balance DECIMAL(15,2);
    DECLARE v_status  VARCHAR(10);
    DECLARE v_min     DECIMAL(15,2);
    DECLARE v_new     DECIMAL(15,2);

    SELECT a.balance, a.status, t.min_balance INTO v_balance, v_status, v_min
      FROM Account a JOIN Account_Type t ON t.type_id = a.type_id
     WHERE a.account_id = p_account_id
       FOR UPDATE;

    IF v_status IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Account not found.';
    END IF;
    IF v_status <> 'active' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Account is not active (frozen or closed).';
    END IF;

    IF p_direction = 'C' THEN
        SET v_new = v_balance + p_amount;
    ELSE
        SET v_new = v_balance - p_amount;
        IF v_new < 0 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Insufficient funds.';
        END IF;
        IF p_check_min = 1 AND v_new < v_min THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Transaction rejected: balance would fall below the minimum balance for this account type.';
        END IF;
    END IF;

    UPDATE Account SET balance = v_new WHERE account_id = p_account_id;

    INSERT INTO `Transaction`
        (account_id, txn_type, amount, balance_after, reference_no, reverses_txn_id, remarks, processed_by)
    VALUES
        (p_account_id, p_type, p_amount, v_new,
         CONCAT('TXN-', UPPER(SUBSTRING(REPLACE(UUID(), '-', ''), 1, 14))),
         p_reverses, p_remarks, p_user);
    SET p_txn_id = LAST_INSERT_ID();

    INSERT INTO Audit_Log (user_id, table_name, record_id, action, old_value, new_value)
    VALUES (p_user, 'Transaction', p_txn_id, 'INSERT',
            CONCAT('balance=', v_balance),
            CONCAT(p_type, ' ', p_amount, ', balance=', v_new));
END$$

CREATE PROCEDURE sp_deposit(
    IN p_account_id INT, IN p_amount DECIMAL(15,2), IN p_user INT,
    IN p_remarks VARCHAR(255), OUT p_txn_id INT)
BEGIN
    IF p_amount IS NULL OR p_amount <= 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Amount must be greater than zero.';
    END IF;
    CALL sp_post_entry(p_account_id, 'deposit', 'C', p_amount, p_user, p_remarks, NULL, 0, p_txn_id);
END$$

CREATE PROCEDURE sp_withdraw(
    IN p_account_id INT, IN p_amount DECIMAL(15,2), IN p_user INT,
    IN p_remarks VARCHAR(255), OUT p_txn_id INT)
BEGIN
    IF p_amount IS NULL OR p_amount <= 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Amount must be greater than zero.';
    END IF;
    CALL sp_post_entry(p_account_id, 'withdrawal', 'D', p_amount, p_user, p_remarks, NULL, 1, p_txn_id);
END$$

-- A transfer either completes in full or not at all (the caller rolls back on any error).
CREATE PROCEDURE sp_transfer(
    IN p_from INT, IN p_to INT, IN p_amount DECIMAL(15,2), IN p_user INT,
    IN p_purpose VARCHAR(255), OUT p_transfer_id INT)
BEGIN
    DECLARE v_out INT;
    DECLARE v_in  INT;
    DECLARE v_lock INT;

    IF p_amount IS NULL OR p_amount <= 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Amount must be greater than zero.';
    END IF;
    IF p_from = p_to THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Source and destination accounts must be different.';
    END IF;

    -- Lock both rows in a fixed order (lowest id first) to avoid deadlocks.
    SELECT account_id INTO v_lock FROM Account
     WHERE account_id = LEAST(p_from, p_to) FOR UPDATE;
    SELECT account_id INTO v_lock FROM Account
     WHERE account_id = GREATEST(p_from, p_to) FOR UPDATE;

    CALL sp_post_entry(p_from, 'transfer_out', 'D', p_amount, p_user, p_purpose, NULL, 1, v_out);
    CALL sp_post_entry(p_to,   'transfer_in',  'C', p_amount, p_user, p_purpose, NULL, 0, v_in);

    INSERT INTO Transfer (debit_txn_id, credit_txn_id, purpose) VALUES (v_out, v_in, p_purpose);
    SET p_transfer_id = LAST_INSERT_ID();

    INSERT INTO Audit_Log (user_id, table_name, record_id, action, new_value)
    VALUES (p_user, 'Transfer', p_transfer_id, 'INSERT',
            CONCAT('account ', p_from, ' -> account ', p_to, ', amount=', p_amount));
END$$

-- Correct a deposit or withdrawal with a new, linked reversal entry.
CREATE PROCEDURE sp_reverse(
    IN p_txn_id INT, IN p_user INT, IN p_remarks VARCHAR(255), OUT p_new_txn_id INT)
BEGIN
    DECLARE v_account INT;
    DECLARE v_type    VARCHAR(20);
    DECLARE v_amount  DECIMAL(15,2);
    DECLARE v_ref     VARCHAR(30);

    SELECT account_id, txn_type, amount, reference_no INTO v_account, v_type, v_amount, v_ref
      FROM `Transaction` WHERE transaction_id = p_txn_id FOR UPDATE;

    IF v_type IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Transaction not found.';
    END IF;
    IF v_type NOT IN ('deposit', 'withdrawal') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Only deposits and withdrawals can be reversed. Correct a transfer with a new transfer.';
    END IF;
    IF EXISTS (SELECT 1 FROM `Transaction` WHERE reverses_txn_id = p_txn_id) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This transaction has already been reversed.';
    END IF;

    CALL sp_post_entry(v_account, 'reversal',
                       IF(v_type = 'deposit', 'D', 'C'),
                       v_amount, p_user,
                       CONCAT('Reversal of ', v_ref, IF(p_remarks IS NULL OR p_remarks = '', '', CONCAT(': ', p_remarks))),
                       p_txn_id, 0, p_new_txn_id);
END$$

-- Opens an account and registers its primary holder in one step.
CREATE PROCEDURE sp_open_account(
    IN p_type_id INT, IN p_branch_id INT, IN p_client_id INT, IN p_user INT,
    OUT p_account_id INT)
BEGIN
    DECLARE v_status VARCHAR(10);
    DECLARE v_prefix VARCHAR(3);

    SELECT status INTO v_status FROM Client WHERE client_id = p_client_id;
    IF v_status IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Client not found.';
    END IF;
    IF v_status <> 'active' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Cannot open an account for an inactive client.';
    END IF;

    SELECT UPPER(LEFT(name, 3)) INTO v_prefix FROM Account_Type WHERE type_id = p_type_id;
    IF v_prefix IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Account type not found.';
    END IF;

    INSERT INTO Account (account_no, type_id, branch_id)
    VALUES (LEFT(REPLACE(UUID(), '-', ''), 20), p_type_id, p_branch_id);
    SET p_account_id = LAST_INSERT_ID();

    UPDATE Account
       SET account_no = CONCAT(v_prefix, '-', LPAD(p_branch_id, 2, '0'), '-', LPAD(p_account_id, 8, '0'))
     WHERE account_id = p_account_id;

    INSERT INTO Account_Holder (account_id, client_id, holder_role)
    VALUES (p_account_id, p_client_id, 'primary');

    INSERT INTO Audit_Log (user_id, table_name, record_id, action, new_value)
    VALUES (p_user, 'Account', p_account_id, 'INSERT',
            CONCAT('type_id=', p_type_id, ', primary client_id=', p_client_id));
END$$

-- Changes an account's status (soft close instead of delete).
CREATE PROCEDURE sp_set_account_status(
    IN p_account_id INT, IN p_status VARCHAR(10), IN p_user INT)
BEGIN
    DECLARE v_old     VARCHAR(10);
    DECLARE v_balance DECIMAL(15,2);
    DECLARE v_payout  INT;

    SELECT status, balance INTO v_old, v_balance
      FROM Account WHERE account_id = p_account_id FOR UPDATE;

    IF v_old IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Account not found.';
    END IF;
    IF p_status NOT IN ('active', 'frozen', 'closed') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Invalid account status.';
    END IF;
    IF v_old = 'closed' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'A closed account cannot be reopened.';
    END IF;
    IF p_status = 'closed' AND v_old <> 'active' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Reactivate the account before closing it.';
    END IF;

    -- Closing pays out any remaining balance (the minimum balance does not apply to a closure).
    IF p_status = 'closed' AND v_balance > 0 THEN
        CALL sp_post_entry(p_account_id, 'withdrawal', 'D', v_balance, p_user,
                           'Closing balance payout', NULL, 0, v_payout);
    END IF;

    UPDATE Account SET status = p_status WHERE account_id = p_account_id;

    INSERT INTO Audit_Log (user_id, table_name, record_id, action, old_value, new_value)
    VALUES (p_user, 'Account', p_account_id, 'STATUS_CHANGE', v_old, p_status);
END$$

DELIMITER ;

-- ---------- VIEWS ----------

CREATE VIEW v_account_summary AS
SELECT a.account_id,
       a.account_no,
       t.name AS account_type,
       b.name AS branch,
       GROUP_CONCAT(CONCAT(c.first_name, ' ', c.last_name)
                    ORDER BY h.holder_role = 'primary' DESC, c.last_name
                    SEPARATOR ', ') AS holders,
       a.balance,
       a.status,
       a.opened_at
  FROM Account a
  JOIN Account_Type   t ON t.type_id    = a.type_id
  JOIN Branch         b ON b.branch_id  = a.branch_id
  JOIN Account_Holder h ON h.account_id = a.account_id
  JOIN Client         c ON c.client_id  = h.client_id
 GROUP BY a.account_id, a.account_no, t.name, b.name, a.balance, a.status, a.opened_at;
