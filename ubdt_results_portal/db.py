import sqlite3
from contextlib import contextmanager
from typing import Any, Iterable, Optional

import pymysql
from pymysql.cursors import DictCursor
from werkzeug.security import generate_password_hash

from config import Config


class _SQLiteCursorWrapper:
    """Thin adapter so SQLite (test-only) mirrors PyMySQL DictCursor behavior."""

    def __init__(self, cur: sqlite3.Cursor):
        self._cur = cur

    def execute(self, sql: str, params: Optional[Iterable[Any]] = None):
        adapted = sql.replace("%s", "?")
        if params is None:
            return self._cur.execute(adapted)
        return self._cur.execute(adapted, tuple(params))

    def executemany(self, sql: str, seq_of_params: Iterable[Iterable[Any]]):
        adapted = sql.replace("%s", "?")
        return self._cur.executemany(adapted, seq_of_params)

    def fetchone(self):
        row = self._cur.fetchone()
        return dict(row) if row is not None else None

    def fetchall(self):
        return [dict(r) for r in self._cur.fetchall()]

    @property
    def lastrowid(self):
        return self._cur.lastrowid

    @property
    def rowcount(self):
        return self._cur.rowcount

    def close(self):
        self._cur.close()


class _SQLiteConnWrapper:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def cursor(self):
        return _SQLiteCursorWrapper(self._conn.cursor())

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def get_connection(include_db: bool = True):
    """Open a database connection (MySQL by default via PyMySQL)."""
    if Config.DB_BACKEND == "sqlite":
        conn = sqlite3.connect(Config.SQLITE_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return _SQLiteConnWrapper(conn)

    kwargs = {
        "host": Config.MYSQL_HOST,
        "port": Config.MYSQL_PORT,
        "user": Config.MYSQL_USER,
        "password": Config.MYSQL_PASSWORD,
        "charset": "utf8mb4",
        "cursorclass": DictCursor,
        "autocommit": False,
        "connect_timeout": 5,
    }
    if include_db:
        kwargs["database"] = Config.MYSQL_DB
    return pymysql.connect(**kwargs)


@contextmanager
def db_session(commit: bool = False):
    conn = get_connection(include_db=True)
    cur = conn.cursor()
    try:
        yield cur
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def query_one(sql: str, params: Optional[Iterable[Any]] = None):
    with db_session(commit=False) as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def query_all(sql: str, params: Optional[Iterable[Any]] = None):
    with db_session(commit=False) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def execute_write(sql: str, params: Optional[Iterable[Any]] = None) -> int:
    with db_session(commit=True) as cur:
        cur.execute(sql, params)
        return cur.lastrowid


def init_sqlite_schema(conn: _SQLiteConnWrapper):
    """Test-only schema mirroring schema.sql for automated verification."""
    raw = conn._conn
    raw.executescript(
        """
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usn TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            semester INTEGER NOT NULL CHECK (semester BETWEEN 1 AND 8),
            branch TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS staff (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            staff_id TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            department TEXT NOT NULL DEFAULT 'Administration',
            email TEXT,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'staff' CHECK (role IN ('staff', 'admin')),
            is_active INTEGER NOT NULL DEFAULT 1,
            created_by TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS subjects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject_code TEXT NOT NULL,
            subject_name TEXT NOT NULL,
            semester INTEGER NOT NULL CHECK (semester BETWEEN 1 AND 8),
            branch TEXT NOT NULL,
            is_cie_only INTEGER NOT NULL DEFAULT 0,
            max_marks REAL NOT NULL DEFAULT 100.0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (branch, semester, subject_code)
        );

        CREATE TABLE IF NOT EXISTS marksheets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            usn TEXT NOT NULL,
            student_name TEXT NOT NULL,
            semester INTEGER NOT NULL CHECK (semester BETWEEN 1 AND 8),
            branch TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            stored_filename TEXT NOT NULL UNIQUE,
            file_type TEXT NOT NULL,
            file_size INTEGER NOT NULL DEFAULT 0,
            raw_ocr_text TEXT,
            ocr_extracted_json TEXT,
            status TEXT NOT NULL DEFAULT 'Draft'
                CHECK (status IN ('Draft', 'Submitted', 'Verified', 'Rejected / Correction Required')),
            total_subjects INTEGER NOT NULL DEFAULT 0,
            grand_total_marks REAL NOT NULL DEFAULT 0.0,
            grand_max_marks REAL NOT NULL DEFAULT 0.0,
            overall_percentage REAL NOT NULL DEFAULT 0.0,
            staff_remarks TEXT,
            submitted_at DATETIME,
            reviewed_by INTEGER REFERENCES staff(id) ON DELETE SET NULL,
            reviewed_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS subject_marks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            marksheet_id INTEGER NOT NULL REFERENCES marksheets(id) ON DELETE CASCADE,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            subject_id INTEGER REFERENCES subjects(id) ON DELETE SET NULL,
            usn TEXT NOT NULL,
            semester INTEGER NOT NULL,
            branch TEXT NOT NULL,
            subject_code TEXT NOT NULL,
            subject_name TEXT NOT NULL,
            internal_marks REAL NOT NULL,
            internal_max REAL NOT NULL DEFAULT 50.0,
            external_marks REAL NOT NULL,
            external_max REAL NOT NULL DEFAULT 50.0,
            total_marks REAL NOT NULL,
            max_marks REAL NOT NULL DEFAULT 100.0,
            percentage REAL NOT NULL,
            result_status TEXT NOT NULL DEFAULT 'PASS',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (marksheet_id, subject_code)
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_type TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            action TEXT NOT NULL,
            target_type TEXT,
            target_id TEXT,
            details TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    raw.commit()


def init_database(seed_admin: bool = True):
    """Create database & tables (MySQL) and bootstrap default admin account."""
    if Config.DB_BACKEND == "sqlite":
        conn = get_connection()
        try:
            init_sqlite_schema(conn)
        finally:
            conn.close()
    else:
        conn = get_connection(include_db=False)
        cur = conn.cursor()
        try:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{Config.MYSQL_DB}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
            conn.commit()
        finally:
            cur.close()
            conn.close()

        conn = get_connection(include_db=True)
        cur = conn.cursor()
        try:
            statements = [
                """
                CREATE TABLE IF NOT EXISTS students (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    usn VARCHAR(20) NOT NULL UNIQUE,
                    name VARCHAR(120) NOT NULL,
                    semester TINYINT NOT NULL,
                    branch VARCHAR(10) NOT NULL,
                    password_hash VARCHAR(255) NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    CONSTRAINT chk_student_sem CHECK (semester BETWEEN 1 AND 8),
                    INDEX idx_students_sem_branch (semester, branch),
                    INDEX idx_students_name (name)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """,
                """
                CREATE TABLE IF NOT EXISTS staff (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    staff_id VARCHAR(40) NOT NULL UNIQUE,
                    name VARCHAR(120) NOT NULL,
                    department VARCHAR(80) NOT NULL DEFAULT 'Administration',
                    email VARCHAR(120) NULL,
                    password_hash VARCHAR(255) NOT NULL,
                    role ENUM('staff', 'admin') NOT NULL DEFAULT 'staff',
                    is_active TINYINT(1) NOT NULL DEFAULT 1,
                    created_by VARCHAR(40) NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    INDEX idx_staff_role_active (role, is_active)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """,
                """
                CREATE TABLE IF NOT EXISTS subjects (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    subject_code VARCHAR(25) NOT NULL,
                    subject_name VARCHAR(180) NOT NULL,
                    semester TINYINT NOT NULL,
                    branch VARCHAR(10) NOT NULL,
                    is_cie_only TINYINT(1) NOT NULL DEFAULT 0,
                    max_marks DECIMAL(6,2) NOT NULL DEFAULT 100.00,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    CONSTRAINT chk_subject_sem CHECK (semester BETWEEN 1 AND 8),
                    UNIQUE KEY uq_subject_dept_sem_code (branch, semester, subject_code),
                    INDEX idx_subjects_dept_sem (branch, semester)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """,
                """
                CREATE TABLE IF NOT EXISTS marksheets (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    student_id INT NOT NULL,
                    usn VARCHAR(20) NOT NULL,
                    student_name VARCHAR(120) NOT NULL,
                    semester TINYINT NOT NULL,
                    branch VARCHAR(10) NOT NULL,
                    original_filename VARCHAR(255) NOT NULL,
                    stored_filename VARCHAR(255) NOT NULL UNIQUE,
                    file_type VARCHAR(16) NOT NULL,
                    file_size INT NOT NULL DEFAULT 0,
                    raw_ocr_text LONGTEXT NULL,
                    ocr_extracted_json LONGTEXT NULL,
                    status ENUM('Draft', 'Submitted', 'Verified', 'Rejected / Correction Required') NOT NULL DEFAULT 'Draft',
                    total_subjects INT NOT NULL DEFAULT 0,
                    grand_total_marks DECIMAL(8,2) NOT NULL DEFAULT 0.00,
                    grand_max_marks DECIMAL(8,2) NOT NULL DEFAULT 0.00,
                    overall_percentage DECIMAL(6,2) NOT NULL DEFAULT 0.00,
                    staff_remarks TEXT NULL,
                    submitted_at DATETIME NULL,
                    reviewed_by INT NULL,
                    reviewed_at DATETIME NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    CONSTRAINT fk_marksheets_student FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
                    CONSTRAINT fk_marksheets_reviewer FOREIGN KEY (reviewed_by) REFERENCES staff(id) ON DELETE SET NULL,
                    CONSTRAINT chk_marksheet_sem CHECK (semester BETWEEN 1 AND 8),
                    INDEX idx_marksheets_student (student_id),
                    INDEX idx_marksheets_student_sem (student_id, semester),
                    INDEX idx_marksheets_usn (usn),
                    INDEX idx_marksheets_status (status),
                    INDEX idx_marksheets_sem_branch (semester, branch),
                    INDEX idx_marksheets_dept_sem_status (branch, semester, status)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """,
                """
                CREATE TABLE IF NOT EXISTS subject_marks (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    marksheet_id INT NOT NULL,
                    student_id INT NOT NULL,
                    subject_id INT NULL,
                    usn VARCHAR(20) NOT NULL,
                    semester TINYINT NOT NULL,
                    branch VARCHAR(10) NOT NULL,
                    subject_code VARCHAR(25) NOT NULL,
                    subject_name VARCHAR(180) NOT NULL,
                    internal_marks DECIMAL(6,2) NOT NULL,
                    internal_max DECIMAL(6,2) NOT NULL DEFAULT 50.00,
                    external_marks DECIMAL(6,2) NOT NULL,
                    external_max DECIMAL(6,2) NOT NULL DEFAULT 50.00,
                    total_marks DECIMAL(6,2) NOT NULL,
                    max_marks DECIMAL(6,2) NOT NULL DEFAULT 100.00,
                    percentage DECIMAL(6,2) NOT NULL,
                    result_status VARCHAR(16) NOT NULL DEFAULT 'PASS',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    CONSTRAINT fk_marks_marksheet FOREIGN KEY (marksheet_id) REFERENCES marksheets(id) ON DELETE CASCADE,
                    CONSTRAINT fk_marks_student FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
                    CONSTRAINT fk_marks_subject FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE SET NULL,
                    UNIQUE KEY uq_marksheet_subject (marksheet_id, subject_code),
                    INDEX idx_marks_subject_code (subject_code),
                    INDEX idx_marks_usn (usn),
                    INDEX idx_marks_sem_branch (semester, branch),
                    INDEX idx_marks_dept_sem_code (branch, semester, subject_code),
                    INDEX idx_marks_student_sem_code (student_id, semester, subject_code)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """,
                """
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    actor_type ENUM('student', 'staff', 'admin', 'system') NOT NULL,
                    actor_id VARCHAR(40) NOT NULL,
                    action VARCHAR(80) NOT NULL,
                    target_type VARCHAR(40) NULL,
                    target_id VARCHAR(40) NULL,
                    details TEXT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_audit_actor (actor_type, actor_id),
                    INDEX idx_audit_target (target_type, target_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """,
            ]
            for stmt in statements:
                cur.execute(stmt)
            conn.commit()
        finally:
            cur.close()
            conn.close()

    migrate_database()

    if seed_admin:
        existing = query_one(
            "SELECT id FROM staff WHERE staff_id = %s", (Config.DEFAULT_ADMIN_ID,)
        )
        if not existing:
            execute_write(
                """
                INSERT INTO staff (staff_id, name, department, email, password_hash, role, is_active, created_by)
                VALUES (%s, %s, %s, %s, %s, %s, 1, 'SYSTEM')
                """,
                (
                    Config.DEFAULT_ADMIN_ID,
                    Config.DEFAULT_ADMIN_NAME,
                    "Administration",
                    "admin@ubdtce.org",
                    generate_password_hash(Config.DEFAULT_ADMIN_PASSWORD),
                    "admin",
                ),
            )


def upsert_subject_in_cursor(
    cur,
    branch: str,
    semester: int,
    subject_code: str,
    subject_name: str,
    is_cie_only: bool = False,
    max_marks: float = 100.0,
) -> int:
    """Return subjects.id for (branch, semester, subject_code), inserting/updating canonical name if needed."""
    b = (branch or "").strip().upper()
    sem = int(semester)
    code = (subject_code or "").strip().upper()
    name = " ".join((subject_name or "").split()).strip()
    cie_flag = 1 if is_cie_only else 0

    cur.execute(
        "SELECT id, subject_name FROM subjects WHERE branch = %s AND semester = %s AND subject_code = %s",
        (b, sem, code),
    )
    existing = cur.fetchone()
    if existing:
        # Keep the longer / cleaner non-empty subject name when updating
        if name and (not existing["subject_name"] or len(name) > len(existing["subject_name"])):
            cur.execute(
                "UPDATE subjects SET subject_name = %s, is_cie_only = %s, max_marks = %s, updated_at = CURRENT_TIMESTAMP WHERE id = %s",
                (name, cie_flag, max_marks, existing["id"]),
            )
        return existing["id"]

    cur.execute(
        """
        INSERT INTO subjects (subject_code, subject_name, semester, branch, is_cie_only, max_marks)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (code, name or code, sem, b, cie_flag, max_marks),
    )
    return cur.lastrowid


def migrate_database():
    """Idempotently add new tables, columns, indexes, and backfill existing rows without losing data."""
    from services.validation import evaluate_vtu_pass_fail

    if Config.DB_BACKEND == "sqlite":
        with db_session(commit=True) as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS subjects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    subject_code TEXT NOT NULL,
                    subject_name TEXT NOT NULL,
                    semester INTEGER NOT NULL CHECK (semester BETWEEN 1 AND 8),
                    branch TEXT NOT NULL,
                    is_cie_only INTEGER NOT NULL DEFAULT 0,
                    max_marks REAL NOT NULL DEFAULT 100.0,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (branch, semester, subject_code)
                )
                """
            )
            cur.execute("PRAGMA table_info(subject_marks)")
            cols = {r["name"] for r in cur.fetchall()}
            if "subject_id" not in cols:
                cur.execute("ALTER TABLE subject_marks ADD COLUMN subject_id INTEGER REFERENCES subjects(id) ON DELETE SET NULL")
            if "result_status" not in cols:
                cur.execute("ALTER TABLE subject_marks ADD COLUMN result_status TEXT NOT NULL DEFAULT 'PASS'")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_marksheets_dept_sem_status ON marksheets (branch, semester, status)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_marksheets_student_sem ON marksheets (student_id, semester)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_marks_dept_sem_code ON subject_marks (branch, semester, subject_code)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_marks_student_sem_code ON subject_marks (student_id, semester, subject_code)")
    else:
        with db_session(commit=True) as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS subjects (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    subject_code VARCHAR(25) NOT NULL,
                    subject_name VARCHAR(180) NOT NULL,
                    semester TINYINT NOT NULL,
                    branch VARCHAR(10) NOT NULL,
                    is_cie_only TINYINT(1) NOT NULL DEFAULT 0,
                    max_marks DECIMAL(6,2) NOT NULL DEFAULT 100.00,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    CONSTRAINT chk_subject_sem CHECK (semester BETWEEN 1 AND 8),
                    UNIQUE KEY uq_subject_dept_sem_code (branch, semester, subject_code),
                    INDEX idx_subjects_dept_sem (branch, semester)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """
            )

            cur.execute(
                """
                SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'subject_marks'
                """
            )
            cols = {r["COLUMN_NAME"] for r in cur.fetchall()}
            if "subject_id" not in cols:
                cur.execute("ALTER TABLE subject_marks ADD COLUMN subject_id INT NULL AFTER student_id")
            if "result_status" not in cols:
                cur.execute("ALTER TABLE subject_marks ADD COLUMN result_status VARCHAR(16) NOT NULL DEFAULT 'PASS' AFTER percentage")

            cur.execute(
                """
                SELECT CONSTRAINT_NAME FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
                WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'subject_marks'
                  AND CONSTRAINT_NAME = 'fk_marks_subject'
                """
            )
            if not cur.fetchone():
                cur.execute(
                    "ALTER TABLE subject_marks ADD CONSTRAINT fk_marks_subject "
                    "FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE SET NULL"
                )

            index_defs = [
                ("marksheets", "idx_marksheets_dept_sem_status", "CREATE INDEX idx_marksheets_dept_sem_status ON marksheets (branch, semester, status)"),
                ("marksheets", "idx_marksheets_student_sem", "CREATE INDEX idx_marksheets_student_sem ON marksheets (student_id, semester)"),
                ("subject_marks", "idx_marks_dept_sem_code", "CREATE INDEX idx_marks_dept_sem_code ON subject_marks (branch, semester, subject_code)"),
                ("subject_marks", "idx_marks_student_sem_code", "CREATE INDEX idx_marks_student_sem_code ON subject_marks (student_id, semester, subject_code)"),
            ]
            for tbl, idx_name, ddl in index_defs:
                cur.execute(
                    """
                    SELECT INDEX_NAME FROM INFORMATION_SCHEMA.STATISTICS
                    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND INDEX_NAME = %s
                    """,
                    (tbl, idx_name),
                )
                if not cur.fetchone():
                    cur.execute(ddl)

    # Backfill subjects table, subject_id, and result_status for existing rows
    with db_session(commit=True) as cur:
        cur.execute(
            """
            SELECT id, branch, semester, subject_code, subject_name,
                   internal_marks, internal_max, external_marks, external_max,
                   total_marks, max_marks, subject_id, result_status
            FROM subject_marks
            """
        )
        rows = cur.fetchall()
        for r in rows:
            res = evaluate_vtu_pass_fail(
                r["subject_code"],
                r["subject_name"],
                float(r["internal_marks"]),
                float(r["external_marks"]),
                float(r["total_marks"]),
                internal_max=float(r["internal_max"] or 50.0),
                external_max=float(r["external_max"] or 50.0),
                max_marks=float(r["max_marks"] or 100.0),
            )
            sid = r["subject_id"]
            if sid is None:
                sid = upsert_subject_in_cursor(
                    cur,
                    r["branch"],
                    int(r["semester"]),
                    r["subject_code"],
                    r["subject_name"],
                    is_cie_only=res["is_cie_only"],
                    max_marks=float(r["max_marks"] or 100.0),
                )
            if r["subject_id"] != sid or r["result_status"] != res["status"]:
                cur.execute(
                    "UPDATE subject_marks SET subject_id = %s, result_status = %s WHERE id = %s",
                    (sid, res["status"], r["id"]),
                )


def log_audit(
    actor_type: str,
    actor_id: str,
    action: str,
    target_type: Optional[str] = None,
    target_id: Optional[str] = None,
    details: Optional[str] = None,
):
    try:
        execute_write(
            """
            INSERT INTO audit_logs (actor_type, actor_id, action, target_type, target_id, details)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (actor_type, str(actor_id), action, target_type, str(target_id) if target_id else None, details),
        )
    except Exception:
        # Never block main user workflows if audit logging hits an error
        pass
