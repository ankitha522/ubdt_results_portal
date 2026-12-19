"""UBDT College of Engineering, Davangere (VTU Belagavi) — Academic Results & OCR Marksheet Portal."""
import json
import os
import secrets
import uuid
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from config import (
    BRANCHES,
    BRANCH_MAP,
    Config,
    INDIVIDUAL_VISIBLE_STATUSES,
    OFFICIAL_RESULT_STATUSES,
    RESULT_COUNTED_STATUSES,
    SEMESTERS,
    STAFF_VISIBLE_STATUSES,
    STATUS_DRAFT,
    STATUS_REJECTED,
    STATUS_SUBMITTED,
    STATUS_VERIFIED,
)
from db import db_session, execute_write, log_audit, query_all, query_one, upsert_subject_in_cursor
from services.export_service import generate_subject_excel, generate_subject_pdf
from services.ocr_service import extract_marksheet_data
from services.validation import evaluate_vtu_pass_fail, validate_and_recalculate_submission, validate_usn

app = Flask(__name__)
app.config.from_object(Config)
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)


# ---------------------------------------------------------------------------
# Security & Template Helpers
# ---------------------------------------------------------------------------

def _get_csrf_token() -> str:
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(24)
    return session["_csrf_token"]


def _verify_csrf() -> bool:
    token = request.form.get("_csrf_token") or request.headers.get("X-CSRF-Token")
    expected = session.get("_csrf_token")
    return bool(token and expected and secrets.compare_digest(token, expected))


@app.before_request
def csrf_protect():
    if request.method == "POST":
        if not _verify_csrf():
            if request.is_json or request.path.endswith("/extract") or request.path.endswith("/save"):
                return jsonify({"ok": False, "errors": ["Security token expired. Please refresh the page."]}), 400
            flash("Your session form token expired. Please try again.", "error")
            return redirect(request.referrer or url_for("index"))


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


@app.context_processor
def inject_globals():
    pending_count = 0
    if session.get("role") in ("staff", "admin"):
        try:
            row = query_one("SELECT COUNT(*) AS cnt FROM marksheets WHERE status = %s", (STATUS_SUBMITTED,))
            pending_count = int(row["cnt"]) if row else 0
        except Exception:
            pending_count = 0
    return {
        "csrf_token": _get_csrf_token,
        "BRANCHES": BRANCHES,
        "BRANCH_MAP": BRANCH_MAP,
        "SEMESTERS": SEMESTERS,
        "STATUS_DRAFT": STATUS_DRAFT,
        "STATUS_SUBMITTED": STATUS_SUBMITTED,
        "STATUS_VERIFIED": STATUS_VERIFIED,
        "STATUS_REJECTED": STATUS_REJECTED,
        "pending_verification_count": pending_count,
        "current_year": datetime.now().year,
    }


@app.template_filter("fmt_num")
def fmt_num_filter(val):
    if val is None:
        return "0"
    f = float(val)
    return str(int(f)) if f.is_integer() else f"{f:.2f}"


@app.template_filter("fmt_date")
def fmt_date_filter(val):
    if not val:
        return "—"
    if isinstance(val, datetime):
        return val.strftime("%d %b %Y, %I:%M %p")
    return str(val)[:19]


def _allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in app.config["ALLOWED_EXTENSIONS"]


def _verify_file_signature(file_storage, ext: str) -> bool:
    """Validate basic magic bytes for JPG/PNG/PDF uploads."""
    pos = file_storage.stream.tell()
    head = file_storage.stream.read(16)
    file_storage.stream.seek(pos)
    if ext in ("jpg", "jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == "pdf":
        return head.startswith(b"%PDF")
    return False


# ---------------------------------------------------------------------------
# Auth Decorators
# ---------------------------------------------------------------------------

def student_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "student" or not session.get("user_id"):
            flash("Please log in with your Student USN to continue.", "warning")
            return redirect(url_for("student_login"))
        return view(*args, **kwargs)
    return wrapped


def staff_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") not in ("staff", "admin") or not session.get("staff_pk"):
            flash("Authorized staff login required.", "warning")
            return redirect(url_for("staff_login"))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "admin" or not session.get("staff_pk"):
            flash("Administrator privileges required for staff account management.", "error")
            return redirect(url_for("staff_dashboard"))
        return view(*args, **kwargs)
    return wrapped


# ---------------------------------------------------------------------------
# Data Query Helpers
# ---------------------------------------------------------------------------

def _fetch_individual_student_results(usn: str, include_rejected: bool = False) -> Optional[Dict]:
    """Build complete individual academic result structure for a USN."""
    usn = usn.strip().upper()
    student = query_one(
        "SELECT id, usn, name, semester, branch, created_at FROM students WHERE usn = %s",
        (usn,),
    )
    if not student:
        return None

    allowed = list(RESULT_COUNTED_STATUSES)
    if include_rejected:
        allowed.append(STATUS_REJECTED)
    placeholders = ",".join(["%s"] * len(allowed))

    marksheets = query_all(
        f"""
        SELECT m.*, st.name AS reviewer_name, st.staff_id AS reviewer_code
        FROM marksheets m
        LEFT JOIN staff st ON m.reviewed_by = st.id
        WHERE m.student_id = %s AND m.status IN ({placeholders})
        ORDER BY m.semester ASC, m.submitted_at DESC, m.id DESC
        """,
        (student["id"], *allowed),
    )

    subjects = query_all(
        f"""
        SELECT sm.*, m.status, m.submitted_at, m.reviewed_at
        FROM subject_marks sm
        JOIN marksheets m ON sm.marksheet_id = m.id
        WHERE sm.student_id = %s AND m.status IN ({placeholders})
        ORDER BY sm.semester ASC, sm.subject_code ASC
        """,
        (student["id"], *allowed),
    )

    # Deduplicate by (semester, subject_code) picking the highest-priority (Verified > latest Submitted)
    dedup_subjects: List[Dict] = []
    seen_sem_code = set()
    # Sort so Verified comes before Submitted, then newest marksheet first
    sorted_raw = sorted(
        subjects,
        key=lambda x: (
            int(x["semester"]),
            0 if x["status"] == STATUS_VERIFIED else 1,
            -int(x["marksheet_id"]),
            x["subject_code"],
        ),
    )
    for s in sorted_raw:
        key = (int(s["semester"]), (s["subject_code"] or "").strip().upper())
        if key in seen_sem_code:
            continue
        seen_sem_code.add(key)
        pf = evaluate_vtu_pass_fail(
            s["subject_code"],
            s["subject_name"],
            float(s["internal_marks"]),
            float(s["external_marks"]),
            float(s["total_marks"]),
            internal_max=float(s.get("internal_max") or 50.0),
            external_max=float(s.get("external_max") or 50.0),
            max_marks=float(s.get("max_marks") or 100.0),
        )
        s["is_pass"] = pf["is_pass"]
        s["result_status"] = pf["status"]
        s["result_reasons"] = pf["reasons"]
        s["result_reason_text"] = pf["reason_text"]
        s["is_cie_only"] = pf["is_cie_only"]
        dedup_subjects.append(s)

    dedup_subjects.sort(key=lambda x: (int(x["semester"]), x["subject_code"]))
    subjects = dedup_subjects

    # Semester-wise performance breakdown
    sem_buckets: Dict[int, Dict] = {}
    for s in subjects:
        sem = int(s["semester"])
        b = sem_buckets.setdefault(
            sem,
            {
                "semester": sem,
                "subjects": [],
                "total_marks": 0.0,
                "max_marks": 0.0,
                "verified_count": 0,
                "submitted_count": 0,
                "passed_count": 0,
                "failed_count": 0,
            },
        )
        b["subjects"].append(s)
        b["total_marks"] += float(s["total_marks"])
        b["max_marks"] += float(s["max_marks"])
        if s["status"] == STATUS_VERIFIED:
            b["verified_count"] += 1
        elif s["status"] == STATUS_SUBMITTED:
            b["submitted_count"] += 1
        if s["is_pass"]:
            b["passed_count"] += 1
        else:
            b["failed_count"] += 1

    semester_summary = []
    for sem in sorted(sem_buckets.keys()):
        b = sem_buckets[sem]
        b["subject_count"] = len(b["subjects"])
        b["percentage"] = round((b["total_marks"] / b["max_marks"]) * 100.0, 2) if b["max_marks"] > 0 else 0.0
        b["status_label"] = (
            STATUS_VERIFIED
            if b["verified_count"] == b["subject_count"] and b["subject_count"] > 0
            else STATUS_SUBMITTED
        )
        semester_summary.append(b)

    total_subjects = len(subjects)
    grand_total = round(sum(float(s["total_marks"]) for s in subjects), 2)
    grand_max = round(sum(float(s["max_marks"]) for s in subjects), 2)
    overall_pct = round((grand_total / grand_max) * 100.0, 2) if grand_max > 0 else 0.0
    total_passed = sum(1 for s in subjects if s["is_pass"])
    total_failed = total_subjects - total_passed

    return {
        "student": student,
        "marksheets": marksheets,
        "subjects": subjects,
        "semester_summary": semester_summary,
        "total_subjects": total_subjects,
        "total_passed": total_passed,
        "total_failed": total_failed,
        "grand_total_marks": grand_total,
        "grand_max_marks": grand_max,
        "overall_percentage": overall_pct,
    }


def _fetch_available_subjects(branch: str, semester: str) -> List[Dict]:
    """Return available subject codes & names strictly for a department (branch) and semester."""
    b = (branch or "").strip().upper()
    sem = (semester or "").strip()
    if b not in BRANCH_MAP or not sem.isdigit() or not (1 <= int(sem) <= 8):
        return []
    sem_i = int(sem)

    rows = query_all(
        """
        SELECT
            UPPER(sm.subject_code) AS code,
            MAX(sm.subject_name) AS name,
            COUNT(DISTINCT CASE WHEN m.status = %s THEN m.student_id END) AS verified_count,
            COUNT(DISTINCT CASE WHEN m.status = %s THEN m.student_id END) AS pending_count
        FROM subject_marks sm
        JOIN marksheets m ON sm.marksheet_id = m.id
        WHERE m.branch = %s AND sm.branch = %s
          AND m.semester = %s AND sm.semester = %s
          AND m.status IN (%s, %s)
        GROUP BY UPPER(sm.subject_code)
        ORDER BY code ASC
        """,
        (STATUS_VERIFIED, STATUS_SUBMITTED, b, b, sem_i, sem_i, STATUS_VERIFIED, STATUS_SUBMITTED),
    )
    return rows


def _empty_class_stats() -> Dict:
    return {
        "count": 0,
        "sum_total_marks": 0.0,
        "sum_max_marks": 0.0,
        "class_percentage": 0.0,
        "average_percentage": 0.0,
        "highest_marks": 0.0,
        "highest_student": None,
        "lowest_marks": 0.0,
        "lowest_student": None,
        "verified_count": 0,
        "submitted_count": 0,
        "pending_excluded_count": 0,
        "passed_count": 0,
        "failed_count": 0,
    }


def _fetch_subject_class_results(
    subject_code: str,
    semester: str = "",
    branch: str = "",
    usn_search: str = "",
) -> Tuple[List[Dict], Dict, str]:
    """
    Query OFFICIAL VERIFIED class results strictly filtered by department (branch), semester, and subject code.
    - Excludes incomplete or unverified (Draft / Submitted / Rejected) records.
    - Deduplicates student records (1 record per student_id, latest verified marksheet).
    - Orders ascending by USN.
    - Class Percentage = (Sum of all students' total marks / Maximum possible total marks of all students) * 100.
    """
    code = (subject_code or "").strip().upper()
    b = (branch or "").strip().upper()
    sem = (semester or "").strip()

    if not code or b not in BRANCH_MAP or not sem.isdigit() or not (1 <= int(sem) <= 8):
        return [], _empty_class_stats(), ""

    sem_i = int(sem)

    # Count unverified (Submitted) records excluded from official calculation
    pending_row = query_one(
        """
        SELECT COUNT(DISTINCT m.student_id) AS cnt
        FROM subject_marks sm
        JOIN marksheets m ON sm.marksheet_id = m.id
        WHERE UPPER(sm.subject_code) = %s
          AND m.branch = %s AND sm.branch = %s
          AND m.semester = %s AND sm.semester = %s
          AND m.status = %s
        """,
        (code, b, b, sem_i, sem_i, STATUS_SUBMITTED),
    )
    pending_excluded = int(pending_row["cnt"]) if pending_row else 0

    sql = """
        SELECT
            sm.subject_code,
            sm.subject_name,
            sm.internal_marks,
            sm.internal_max,
            sm.external_marks,
            sm.external_max,
            sm.total_marks,
            sm.max_marks,
            sm.percentage,
            m.id AS marksheet_id,
            m.student_id,
            m.usn,
            m.student_name,
            m.semester,
            m.branch,
            m.status,
            m.submitted_at,
            m.reviewed_at
        FROM subject_marks sm
        JOIN marksheets m ON sm.marksheet_id = m.id
        WHERE UPPER(sm.subject_code) = %s
          AND m.branch = %s AND sm.branch = %s
          AND m.semester = %s AND sm.semester = %s
          AND m.status = %s
          AND sm.internal_marks IS NOT NULL
          AND sm.external_marks IS NOT NULL
          AND sm.total_marks IS NOT NULL
          AND sm.max_marks > 0
          AND TRIM(sm.subject_name) <> ''
    """
    params: List = [code, b, b, sem_i, sem_i, STATUS_VERIFIED]

    if usn_search:
        sql += " AND UPPER(m.usn) LIKE %s"
        params.append(f"%{usn_search.strip().upper()}%")

    sql += " ORDER BY m.usn ASC, m.reviewed_at DESC, m.id DESC"
    raw_rows = query_all(sql, params)

    # Deduplicate per student_id (avoid counting duplicate student records)
    rows: List[Dict] = []
    seen_students = set()
    for r in raw_rows:
        if r["student_id"] in seen_students:
            continue
        seen_students.add(r["student_id"])
        pf = evaluate_vtu_pass_fail(
            r["subject_code"],
            r["subject_name"],
            float(r["internal_marks"]),
            float(r["external_marks"]),
            float(r["total_marks"]),
            internal_max=float(r.get("internal_max") or 50.0),
            external_max=float(r.get("external_max") or 50.0),
            max_marks=float(r.get("max_marks") or 100.0),
        )
        r["is_pass"] = pf["is_pass"]
        r["result_status"] = pf["status"]
        r["result_reason_text"] = pf["reason_text"]
        rows.append(r)

    rows.sort(key=lambda r: r["usn"].upper())

    if not rows:
        # Try to fetch canonical subject name even if 0 verified records yet
        name_row = query_one(
            """
            SELECT subject_name FROM subject_marks
            WHERE UPPER(subject_code) = %s AND branch = %s AND semester = %s
            ORDER BY id DESC LIMIT 1
            """,
            (code, b, sem_i),
        )
        stats = _empty_class_stats()
        stats["pending_excluded_count"] = pending_excluded
        return [], stats, (name_row["subject_name"] if name_row else "")

    subject_name = rows[0]["subject_name"]
    sum_total = round(sum(float(r["total_marks"]) for r in rows), 2)
    sum_max = round(sum(float(r["max_marks"] or 100.0) for r in rows), 2)
    class_pct = round((sum_total / sum_max) * 100.0, 2) if sum_max > 0 else 0.0
    highest_row = max(rows, key=lambda r: float(r["total_marks"]))
    lowest_row = min(rows, key=lambda r: float(r["total_marks"]))
    passed_count = sum(1 for r in rows if r["is_pass"])
    failed_count = len(rows) - passed_count

    stats = {
        "count": len(rows),
        "sum_total_marks": sum_total,
        "sum_max_marks": sum_max,
        "class_percentage": class_pct,
        "average_percentage": class_pct,
        "highest_marks": float(highest_row["total_marks"]),
        "highest_student": f"{highest_row['usn']} ({highest_row['student_name']})",
        "lowest_marks": float(lowest_row["total_marks"]),
        "lowest_student": f"{lowest_row['usn']} ({lowest_row['student_name']})",
        "verified_count": len(rows),
        "submitted_count": pending_excluded,
        "pending_excluded_count": pending_excluded,
        "passed_count": passed_count,
        "failed_count": failed_count,
    }
    return rows, stats, subject_name


# ---------------------------------------------------------------------------
# Public Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been logged out securely.", "info")
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Student Auth Routes
# ---------------------------------------------------------------------------

@app.route("/student/register", methods=["GET", "POST"])
def student_register():
    if session.get("role") == "student":
        return redirect(url_for("student_dashboard"))

    form_data = {}
    if request.method == "POST":
        usn = (request.form.get("usn") or "").strip().upper()
        name = " ".join((request.form.get("name") or "").split())
        semester = (request.form.get("semester") or "").strip()
        branch = (request.form.get("branch") or "").strip().upper()
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        form_data = {"usn": usn, "name": name, "semester": semester, "branch": branch}
        errors = []

        if not validate_usn(usn):
            errors.append("Please enter a valid VTU USN (e.g., 4UB24EC052).")
        if len(name) < 2:
            errors.append("Student Name must be at least 2 characters.")
        if not semester.isdigit() or not (1 <= int(semester) <= 8):
            errors.append("Please select a valid Semester (1 to 8).")
        if branch not in BRANCH_MAP:
            errors.append("Please select a valid Branch.")
        if len(password) < 6:
            errors.append("Password must be at least 6 characters long.")
        if password != confirm_password:
            errors.append("Password and Confirm Password do not match.")

        if not errors:
            existing = query_one("SELECT id FROM students WHERE usn = %s", (usn,))
            if existing:
                errors.append(f"A student with USN '{usn}' is already registered. Please log in.")

        if errors:
            for err in errors:
                flash(err, "error")
            return render_template("student/register.html", form_data=form_data)

        student_id = execute_write(
            """
            INSERT INTO students (usn, name, semester, branch, password_hash)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (usn, name, int(semester), branch, generate_password_hash(password)),
        )
        log_audit("student", usn, "REGISTER", "student", str(student_id), f"Branch={branch}, Sem={semester}")
        flash("Registration successful! Please log in using your USN and password.", "success")
        return redirect(url_for("student_login"))

    return render_template("student/register.html", form_data=form_data)


@app.route("/student/login", methods=["GET", "POST"])
def student_login():
    if session.get("role") == "student":
        return redirect(url_for("student_dashboard"))

    if request.method == "POST":
        usn = (request.form.get("usn") or "").strip().upper()
        password = request.form.get("password") or ""

        student = query_one("SELECT * FROM students WHERE usn = %s", (usn,))
        if not student or not check_password_hash(student["password_hash"], password):
            flash("Invalid USN or password. Please try again.", "error")
            return render_template("student/login.html", usn=usn)

        session.clear()
        session.permanent = True
        session["role"] = "student"
        session["user_id"] = student["id"]
        session["usn"] = student["usn"]
        session["user_name"] = student["name"]
        session["semester"] = student["semester"]
        session["branch"] = student["branch"]
        _get_csrf_token()
        log_audit("student", student["usn"], "LOGIN")
        flash(f"Welcome back, {student['name']}!", "success")
        return redirect(url_for("student_dashboard"))

    return render_template("student/login.html", usn="")


# ---------------------------------------------------------------------------
# Student Portal Routes
# ---------------------------------------------------------------------------

@app.route("/student/dashboard")
@student_required
def student_dashboard():
    student = query_one("SELECT id, usn, name, semester, branch FROM students WHERE id = %s", (session["user_id"],))
    if not student:
        session.clear()
        return redirect(url_for("student_login"))

    marksheets = query_all(
        """
        SELECT m.*, st.name AS reviewer_name
        FROM marksheets m
        LEFT JOIN staff st ON m.reviewed_by = st.id
        WHERE m.student_id = %s
        ORDER BY m.updated_at DESC, m.id DESC
        """,
        (student["id"],),
    )

    counts = {
        "total": len(marksheets),
        "draft": sum(1 for m in marksheets if m["status"] == STATUS_DRAFT),
        "submitted": sum(1 for m in marksheets if m["status"] == STATUS_SUBMITTED),
        "verified": sum(1 for m in marksheets if m["status"] == STATUS_VERIFIED),
        "rejected": sum(1 for m in marksheets if m["status"] == STATUS_REJECTED),
    }

    return render_template(
        "student/dashboard.html",
        student=student,
        marksheets=marksheets,
        counts=counts,
    )


@app.route("/student/upload", methods=["POST"])
@student_required
def student_upload():
    file = request.files.get("marksheet")
    if not file or not file.filename:
        flash("Please choose a marksheet file (JPG, JPEG, PNG, or PDF).", "error")
        return redirect(url_for("student_dashboard"))

    original_name = secure_filename(file.filename)
    if not _allowed_file(original_name):
        flash("Unsupported file type. Please upload JPG, JPEG, PNG, or PDF only.", "error")
        return redirect(url_for("student_dashboard"))

    ext = original_name.rsplit(".", 1)[1].lower()
    if not _verify_file_signature(file, ext):
        flash("The uploaded file appears corrupted or does not match its extension.", "error")
        return redirect(url_for("student_dashboard"))

    student = query_one("SELECT id, usn, name, semester, branch FROM students WHERE id = %s", (session["user_id"],))
    if not student:
        session.clear()
        return redirect(url_for("student_login"))

    semester_input = (request.form.get("semester") or "").strip()
    sem = int(semester_input) if semester_input.isdigit() and 1 <= int(semester_input) <= 8 else int(student["semester"])

    stored_name = f"{student['usn']}_{uuid.uuid4().hex}.{ext}"
    save_path = Path(app.config["UPLOAD_FOLDER"]) / stored_name
    file.save(str(save_path))
    file_size = save_path.stat().st_size

    marksheet_id = execute_write(
        """
        INSERT INTO marksheets (
            student_id, usn, student_name, semester, branch,
            original_filename, stored_filename, file_type, file_size, status
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            student["id"],
            student["usn"],
            student["name"],
            sem,
            student["branch"],
            original_name,
            stored_name,
            ext,
            file_size,
            STATUS_DRAFT,
        ),
    )
    log_audit("student", student["usn"], "UPLOAD_MARKSHEET", "marksheet", str(marksheet_id), original_name)
    flash("Marksheet uploaded! Click 'Extract Marks' to run OCR extraction.", "success")
    return redirect(url_for("student_marksheet_detail", marksheet_id=marksheet_id))


@app.route("/student/marksheet/<int:marksheet_id>")
@student_required
def student_marksheet_detail(marksheet_id: int):
    ms = query_one(
        """
        SELECT m.*, st.name AS reviewer_name, st.staff_id AS reviewer_code
        FROM marksheets m
        LEFT JOIN staff st ON m.reviewed_by = st.id
        WHERE m.id = %s AND m.student_id = %s
        """,
        (marksheet_id, session["user_id"]),
    )
    if not ms:
        abort(404)

    subjects = query_all(
        """
        SELECT subject_code, subject_name, internal_marks, internal_max,
               external_marks, external_max, total_marks, max_marks, percentage, result_status
        FROM subject_marks
        WHERE marksheet_id = %s
        ORDER BY id ASC
        """,
        (marksheet_id,),
    )

    # If Draft/Rejected has OCR data saved but student has not saved corrected rows yet, pre-populate editor from OCR JSON
    editable = ms["status"] in (STATUS_DRAFT, STATUS_REJECTED)
    if editable and not subjects and ms.get("ocr_extracted_json"):
        try:
            ocr_payload = json.loads(ms["ocr_extracted_json"])
            subjects = ocr_payload.get("subjects") or []
        except (ValueError, TypeError):
            subjects = []

    return render_template(
        "student/marksheet.html",
        ms=ms,
        subjects=subjects,
        editable=editable,
    )


@app.route("/student/marksheet/<int:marksheet_id>/delete", methods=["POST"])
@student_required
def student_delete_marksheet(marksheet_id: int):
    ms = query_one(
        "SELECT id, usn, original_filename, stored_filename, status FROM marksheets WHERE id = %s AND student_id = %s",
        (marksheet_id, session["user_id"]),
    )
    if not ms:
        abort(404)

    if ms["status"] not in (STATUS_DRAFT, STATUS_REJECTED):
        flash(
            f"Cannot delete marksheet with status '{ms['status']}'. "
            "Submitted or verified records can only be changed if returned for correction by staff.",
            "error",
        )
        return redirect(url_for("student_marksheet_detail", marksheet_id=marksheet_id))

    execute_write(
        "DELETE FROM marksheets WHERE id = %s AND student_id = %s",
        (marksheet_id, session["user_id"]),
    )

    # Safely remove uploaded file from disk (guard against path traversal)
    try:
        upload_root = Path(app.config["UPLOAD_FOLDER"]).resolve()
        file_path = (upload_root / ms["stored_filename"]).resolve()
        if file_path.parent == upload_root and file_path.is_file():
            file_path.unlink()
    except OSError:
        pass

    log_audit(
        "student",
        session["usn"],
        "DELETE_MARKSHEET",
        "marksheet",
        str(marksheet_id),
        f"Deleted {ms['status']} file: {ms['original_filename']}",
    )
    flash(f"Marksheet '{ms['original_filename']}' deleted successfully. You can upload the correct marksheet now.", "success")
    return redirect(url_for("student_dashboard"))


@app.route("/student/marksheet/<int:marksheet_id>/file")
@student_required
def student_marksheet_file(marksheet_id: int):
    ms = query_one(
        "SELECT stored_filename, original_filename FROM marksheets WHERE id = %s AND student_id = %s",
        (marksheet_id, session["user_id"]),
    )
    if not ms:
        abort(404)
    return send_from_directory(
        app.config["UPLOAD_FOLDER"],
        ms["stored_filename"],
        as_attachment=False,
        download_name=ms["original_filename"],
    )


@app.route("/student/marksheet/<int:marksheet_id>/extract", methods=["POST"])
@student_required
def student_extract_ocr(marksheet_id: int):
    ms = query_one(
        "SELECT * FROM marksheets WHERE id = %s AND student_id = %s",
        (marksheet_id, session["user_id"]),
    )
    if not ms:
        return jsonify({"ok": False, "errors": ["Marksheet not found."]}), 404

    if ms["status"] not in (STATUS_DRAFT, STATUS_REJECTED):
        return jsonify({
            "ok": False,
            "errors": ["This marksheet is already submitted/verified and cannot be modified."],
        }), 403

    student = query_one(
        "SELECT id, usn, name, semester, branch FROM students WHERE id = %s",
        (session["user_id"],),
    )
    file_path = str(Path(app.config["UPLOAD_FOLDER"]) / ms["stored_filename"])

    try:
        extracted = extract_marksheet_data(file_path, fallback_student=student)
    except Exception as exc:
        return jsonify({
            "ok": False,
            "errors": [f"OCR extraction failed: {exc}. Please verify Tesseract OCR is installed and try a clearer scan."],
        }), 500

    # Persist raw OCR output & extracted JSON separately on the marksheet.
    # Corrected marks are written to `subject_marks` ONLY after the student verifies and saves/submits.
    with db_session(commit=True) as cur:
        cur.execute(
            """
            UPDATE marksheets
            SET raw_ocr_text = %s,
                ocr_extracted_json = %s,
                usn = %s,
                student_name = %s,
                semester = %s,
                branch = %s,
                total_subjects = %s,
                grand_total_marks = %s,
                grand_max_marks = %s,
                overall_percentage = %s,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
            """,
            (
                extracted["raw_ocr_text"],
                json.dumps(extracted, ensure_ascii=False),
                (extracted["usn"] or student["usn"]).upper(),
                extracted["student_name"] or student["name"],
                int(extracted["semester"] or ms["semester"] or student["semester"]),
                (extracted["branch"] or student["branch"]).upper(),
                extracted["total_subjects"],
                extracted["grand_total_marks"],
                extracted["grand_max_marks"],
                extracted["overall_percentage"],
                marksheet_id,
            ),
        )
        # Clear any stale unsaved draft rows so the editable table reflects the fresh OCR extraction
        cur.execute("DELETE FROM subject_marks WHERE marksheet_id = %s", (marksheet_id,))

    log_audit(
        "student",
        student["usn"],
        "RUN_OCR",
        "marksheet",
        str(marksheet_id),
        f"Extracted {extracted['total_subjects']} subjects via {extracted['ocr_engine']}",
    )
    return jsonify({"ok": True, "data": extracted})


@app.route("/student/marksheet/<int:marksheet_id>/save", methods=["POST"])
@student_required
def student_save_or_submit(marksheet_id: int):
    ms = query_one(
        "SELECT * FROM marksheets WHERE id = %s AND student_id = %s",
        (marksheet_id, session["user_id"]),
    )
    if not ms:
        return jsonify({"ok": False, "errors": ["Marksheet not found."]}), 404

    if ms["status"] not in (STATUS_DRAFT, STATUS_REJECTED):
        return jsonify({
            "ok": False,
            "errors": [
                f"This record has status '{ms['status']}' and is locked. "
                "Modifications are only allowed if staff returns it for correction."
            ],
        }), 403

    payload = request.get_json(silent=True) or {}
    action = (payload.get("action") or "draft").strip().lower()
    is_submit = action == "submit"

    metadata = {
        "usn": payload.get("usn", ms["usn"]),
        "student_name": payload.get("student_name", ms["student_name"]),
        "semester": payload.get("semester", ms["semester"]),
        "branch": payload.get("branch", ms["branch"]),
    }
    rows = payload.get("subjects") or []

    # Strictly enforce that a student submits under their own registered USN
    registered_usn = session["usn"].upper()
    if is_submit and metadata["usn"].strip().upper() != registered_usn:
        return jsonify({
            "ok": False,
            "errors": [f"USN must match your registered USN ({registered_usn}). Please correct any OCR error in USN."],
        }), 400

    clean_meta, clean_subjects, errors = validate_and_recalculate_submission(
        metadata, rows, strict=is_submit
    )
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400

    # Prevent duplicate subject records for the same student and semester across active submissions
    if is_submit:
        submitted_codes = [s["subject_code"].upper() for s in clean_subjects]
        if submitted_codes:
            code_ph = ",".join(["%s"] * len(submitted_codes))
            dup_rows = query_all(
                f"""
                SELECT DISTINCT sm.subject_code, m.id AS other_id, m.status
                FROM subject_marks sm
                JOIN marksheets m ON sm.marksheet_id = m.id
                WHERE sm.student_id = %s
                  AND sm.semester = %s
                  AND sm.marksheet_id <> %s
                  AND m.status IN (%s, %s)
                  AND UPPER(sm.subject_code) IN ({code_ph})
                ORDER BY sm.subject_code ASC
                """,
                (session["user_id"], clean_meta["semester"], marksheet_id, STATUS_SUBMITTED, STATUS_VERIFIED, *submitted_codes),
            )
            if dup_rows:
                dup_codes = ", ".join(r["subject_code"] for r in dup_rows[:6])
                return jsonify({
                    "ok": False,
                    "errors": [
                        f"Duplicate subject record(s) found for Semester {clean_meta['semester']}: {dup_codes}. "
                        "You have already submitted these subject(s) in another active marksheet. "
                        "Delete the duplicate draft or contact faculty if a correction is needed."
                    ],
                }), 400

    # Keep draft status when saving draft (or keep Rejected status until resubmitted)
    new_status = STATUS_SUBMITTED if is_submit else ms["status"]
    submitted_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S") if is_submit else ms["submitted_at"]
    staff_remarks = None if is_submit else ms["staff_remarks"]

    with db_session(commit=True) as cur:
        cur.execute(
            """
            UPDATE marksheets
            SET usn = %s,
                student_name = %s,
                semester = %s,
                branch = %s,
                total_subjects = %s,
                grand_total_marks = %s,
                grand_max_marks = %s,
                overall_percentage = %s,
                status = %s,
                submitted_at = %s,
                staff_remarks = %s,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = %s AND student_id = %s
            """,
            (
                clean_meta["usn"] or registered_usn,
                clean_meta["student_name"] or session["user_name"],
                clean_meta["semester"],
                clean_meta["branch"] or session["branch"],
                clean_meta["total_subjects"],
                clean_meta["grand_total_marks"],
                clean_meta["grand_max_marks"],
                clean_meta["overall_percentage"],
                new_status,
                submitted_at,
                staff_remarks,
                marksheet_id,
                session["user_id"],
            ),
        )
        cur.execute("DELETE FROM subject_marks WHERE marksheet_id = %s", (marksheet_id,))
        target_branch = clean_meta["branch"] or session["branch"]
        for subj in clean_subjects:
            subject_id = upsert_subject_in_cursor(
                cur,
                target_branch,
                clean_meta["semester"],
                subj["subject_code"],
                subj["subject_name"],
                is_cie_only=subj.get("is_cie_only", False),
                max_marks=subj["max_marks"],
            )
            cur.execute(
                """
                INSERT INTO subject_marks (
                    marksheet_id, student_id, subject_id, usn, semester, branch,
                    subject_code, subject_name,
                    internal_marks, internal_max,
                    external_marks, external_max,
                    total_marks, max_marks, percentage, result_status
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    marksheet_id,
                    session["user_id"],
                    subject_id,
                    clean_meta["usn"] or registered_usn,
                    clean_meta["semester"],
                    target_branch,
                    subj["subject_code"],
                    subj["subject_name"],
                    subj["internal_marks"],
                    subj["internal_max"],
                    subj["external_marks"],
                    subj["external_max"],
                    subj["total_marks"],
                    subj["max_marks"],
                    subj["percentage"],
                    subj.get("result_status", "PASS"),
                ),
            )

    log_audit(
        "student",
        registered_usn,
        "SUBMIT_MARKSHEET" if is_submit else "SAVE_DRAFT",
        "marksheet",
        str(marksheet_id),
        f"Subjects={clean_meta['total_subjects']}, Pct={clean_meta['overall_percentage']}%",
    )
    msg = (
        "Marksheet and corrected results submitted successfully! Your record is now locked pending faculty verification."
        if is_submit
        else "Draft saved successfully."
    )
    if is_submit:
        flash(msg, "success")
    return jsonify({
        "ok": True,
        "message": msg,
        "status": new_status,
        "summary": clean_meta,
        "subjects": clean_subjects,
    })


@app.route("/student/results")
@student_required
def student_results():
    data = _fetch_individual_student_results(session["usn"], include_rejected=False)
    return render_template("student/results.html", result=data)


# ---------------------------------------------------------------------------
# Staff Auth Routes (No public registration!)
# ---------------------------------------------------------------------------

@app.route("/staff/login", methods=["GET", "POST"])
def staff_login():
    if session.get("role") in ("staff", "admin"):
        return redirect(url_for("staff_dashboard"))

    if request.method == "POST":
        staff_id = (request.form.get("staff_id") or "").strip().upper()
        password = request.form.get("password") or ""

        staff_user = query_one("SELECT * FROM staff WHERE staff_id = %s", (staff_id,))
        if not staff_user or not check_password_hash(staff_user["password_hash"], password):
            flash("Invalid Staff Login ID or password.", "error")
            return render_template("staff/login.html", staff_id=staff_id)

        if not staff_user["is_active"]:
            flash("This staff account has been deactivated. Please contact the administrator.", "error")
            return render_template("staff/login.html", staff_id=staff_id)

        session.clear()
        session.permanent = True
        session["role"] = staff_user["role"]
        session["staff_pk"] = staff_user["id"]
        session["staff_id"] = staff_user["staff_id"]
        session["user_name"] = staff_user["name"]
        session["department"] = staff_user["department"]
        _get_csrf_token()
        log_audit(staff_user["role"], staff_user["staff_id"], "LOGIN")
        flash(f"Welcome, {staff_user['name']}!", "success")
        return redirect(url_for("staff_dashboard"))

    return render_template("staff/login.html", staff_id="")


# ---------------------------------------------------------------------------
# Staff Dashboard & Result Views
# ---------------------------------------------------------------------------

@app.route("/staff/dashboard")
@staff_required
def staff_dashboard():
    total_students = int(query_one("SELECT COUNT(*) AS cnt FROM students")["cnt"])
    total_marksheets = int(query_one("SELECT COUNT(*) AS cnt FROM marksheets")["cnt"])

    placeholders = ",".join(["%s"] * len(STAFF_VISIBLE_STATUSES))
    recent = query_all(
        f"""
        SELECT m.*, st.name AS reviewer_name
        FROM marksheets m
        LEFT JOIN staff st ON m.reviewed_by = st.id
        WHERE m.status IN ({placeholders})
        ORDER BY m.submitted_at DESC, m.updated_at DESC
        LIMIT 8
        """,
        STAFF_VISIBLE_STATUSES,
    )

    counts = {
        "students": total_students,
        "marksheets": total_marksheets,
    }

    return render_template(
        "staff/dashboard.html",
        counts=counts,
        recent=recent,
    )


@app.route("/staff/students")
@staff_required
def staff_students():
    usn_q = (request.args.get("usn") or "").strip().upper()
    sem_q = (request.args.get("semester") or "").strip()
    branch_q = (request.args.get("branch") or "").strip().upper()

    sql = """
        SELECT s.id, s.usn, s.name, s.semester, s.branch, s.created_at,
               SUM(CASE WHEN m.status IN (%s, %s) THEN 1 ELSE 0 END) AS submitted_count,
               SUM(CASE WHEN m.status = %s THEN 1 ELSE 0 END) AS verified_count
        FROM students s
        LEFT JOIN marksheets m ON s.id = m.student_id
        WHERE 1=1
    """
    params: List = [STATUS_SUBMITTED, STATUS_VERIFIED, STATUS_VERIFIED]

    if usn_q:
        sql += " AND (UPPER(s.usn) LIKE %s OR UPPER(s.name) LIKE %s)"
        params.extend([f"%{usn_q}%", f"%{usn_q}%"])
    if sem_q.isdigit():
        sql += " AND s.semester = %s"
        params.append(int(sem_q))
    if branch_q in BRANCH_MAP:
        sql += " AND s.branch = %s"
        params.append(branch_q)

    sql += " GROUP BY s.id, s.usn, s.name, s.semester, s.branch, s.created_at ORDER BY s.usn ASC"
    students = query_all(sql, params)
    return render_template(
        "staff/students.html",
        students=students,
        filters={"usn": usn_q, "semester": sem_q, "branch": branch_q},
    )


@app.route("/staff/submissions")
@staff_required
def staff_submissions():
    usn_q = (request.args.get("usn") or "").strip().upper()
    sem_q = (request.args.get("semester") or "").strip()
    branch_q = (request.args.get("branch") or "").strip().upper()
    status_q = (request.args.get("status") or "").strip()

    placeholders = ",".join(["%s"] * len(STAFF_VISIBLE_STATUSES))
    sql = f"""
        SELECT m.*, st.name AS reviewer_name
        FROM marksheets m
        LEFT JOIN staff st ON m.reviewed_by = st.id
        WHERE m.status IN ({placeholders})
    """
    params: List = list(STAFF_VISIBLE_STATUSES)

    if status_q in STAFF_VISIBLE_STATUSES:
        sql += " AND m.status = %s"
        params.append(status_q)
    if usn_q:
        sql += " AND (UPPER(m.usn) LIKE %s OR UPPER(m.student_name) LIKE %s)"
        params.extend([f"%{usn_q}%", f"%{usn_q}%"])
    if sem_q.isdigit():
        sql += " AND m.semester = %s"
        params.append(int(sem_q))
    if branch_q in BRANCH_MAP:
        sql += " AND m.branch = %s"
        params.append(branch_q)

    sql += " ORDER BY m.submitted_at DESC, m.id DESC"
    submissions = query_all(sql, params)

    return render_template(
        "staff/submissions.html",
        submissions=submissions,
        filters={"usn": usn_q, "semester": sem_q, "branch": branch_q, "status": status_q},
    )


@app.route("/staff/submission/<int:marksheet_id>")
@staff_required
def staff_submission_detail(marksheet_id: int):
    placeholders = ",".join(["%s"] * len(STAFF_VISIBLE_STATUSES))
    ms = query_one(
        f"""
        SELECT m.*, st.name AS reviewer_name, st.staff_id AS reviewer_code
        FROM marksheets m
        LEFT JOIN staff st ON m.reviewed_by = st.id
        WHERE m.id = %s AND m.status IN ({placeholders})
        """,
        (marksheet_id, *STAFF_VISIBLE_STATUSES),
    )
    if not ms:
        abort(404)

    subjects = query_all(
        """
        SELECT * FROM subject_marks
        WHERE marksheet_id = %s
        ORDER BY subject_code ASC
        """,
        (marksheet_id,),
    )

    # Parse original OCR-extracted data so faculty can compare OCR vs student-corrected marks
    ocr_data = None
    ocr_by_code: Dict[str, Dict] = {}
    if ms.get("ocr_extracted_json"):
        try:
            ocr_data = json.loads(ms["ocr_extracted_json"])
            for osub in ocr_data.get("subjects") or []:
                key = (osub.get("subject_code") or "").strip().upper()
                if key:
                    ocr_by_code[key] = osub
        except (ValueError, TypeError):
            ocr_data = None

    comparison_rows = []
    matched_codes = set()
    for s in subjects:
        code = (s["subject_code"] or "").strip().upper()
        matched_codes.add(code)
        orig = ocr_by_code.get(code)
        pf = evaluate_vtu_pass_fail(
            s["subject_code"],
            s["subject_name"],
            float(s["internal_marks"]),
            float(s["external_marks"]),
            float(s["total_marks"]),
            internal_max=float(s.get("internal_max") or 50.0),
            external_max=float(s.get("external_max") or 50.0),
            max_marks=float(s.get("max_marks") or 100.0),
        )
        s["is_pass"] = pf["is_pass"]
        s["result_status"] = pf["status"]
        s["result_reason_text"] = pf["reason_text"]

        changed_fields = []
        if orig is None:
            status_tag = "Added"
        else:
            if (orig.get("subject_name") or "").strip().upper() != (s["subject_name"] or "").strip().upper():
                changed_fields.append("name")
            if float(orig.get("internal_marks") or 0) != float(s["internal_marks"]):
                changed_fields.append("internal")
            if float(orig.get("external_marks") or 0) != float(s["external_marks"]):
                changed_fields.append("external")
            if float(orig.get("total_marks") or 0) != float(s["total_marks"]):
                changed_fields.append("total")
            status_tag = "Corrected" if changed_fields else "Match"

        comparison_rows.append({
            "subject_code": code,
            "ocr": orig,
            "submitted": s,
            "changed_fields": changed_fields,
            "status_tag": status_tag,
        })

    # Include OCR subjects removed by student during correction
    for code, orig in sorted(ocr_by_code.items()):
        if code not in matched_codes:
            comparison_rows.append({
                "subject_code": code,
                "ocr": orig,
                "submitted": None,
                "changed_fields": [],
                "status_tag": "Removed",
            })

    corrected_count = sum(1 for r in comparison_rows if r["status_tag"] in ("Corrected", "Added", "Removed"))

    return render_template(
        "staff/submission_detail.html",
        ms=ms,
        subjects=subjects,
        ocr_data=ocr_data,
        comparison_rows=comparison_rows,
        corrected_count=corrected_count,
    )


@app.route("/staff/submission/<int:marksheet_id>/file")
@staff_required
def staff_submission_file(marksheet_id: int):
    placeholders = ",".join(["%s"] * len(STAFF_VISIBLE_STATUSES))
    ms = query_one(
        f"SELECT stored_filename, original_filename FROM marksheets WHERE id = %s AND status IN ({placeholders})",
        (marksheet_id, *STAFF_VISIBLE_STATUSES),
    )
    if not ms:
        abort(404)
    return send_from_directory(
        app.config["UPLOAD_FOLDER"],
        ms["stored_filename"],
        as_attachment=False,
        download_name=ms["original_filename"],
    )


@app.route("/staff/submission/<int:marksheet_id>/review", methods=["POST"])
@staff_required
def staff_review_submission(marksheet_id: int):
    decision = (request.form.get("decision") or "").strip().lower()
    remarks = (request.form.get("remarks") or "").strip()

    ms = query_one("SELECT id, usn, status FROM marksheets WHERE id = %s", (marksheet_id,))
    if not ms or ms["status"] == STATUS_DRAFT:
        abort(404)

    if decision == "verify":
        new_status = STATUS_VERIFIED
        if not remarks:
            remarks = "Verified against uploaded marksheet."
    elif decision == "reject":
        if len(remarks) < 5:
            flash("Please provide a clear reason / correction instruction before rejecting.", "error")
            return redirect(url_for("staff_submission_detail", marksheet_id=marksheet_id))
        new_status = STATUS_REJECTED
    else:
        flash("Invalid review action.", "error")
        return redirect(url_for("staff_submission_detail", marksheet_id=marksheet_id))

    with db_session(commit=True) as cur:
        cur.execute(
            """
            UPDATE marksheets
            SET status = %s,
                staff_remarks = %s,
                reviewed_by = %s,
                reviewed_at = %s,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
            """,
            (
                new_status,
                remarks,
                session["staff_pk"],
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                marksheet_id,
            ),
        )
        if decision == "verify":
            cur.execute("SELECT * FROM subject_marks WHERE marksheet_id = %s", (marksheet_id,))
            for sm in cur.fetchall():
                pf = evaluate_vtu_pass_fail(
                    sm["subject_code"],
                    sm["subject_name"],
                    float(sm["internal_marks"]),
                    float(sm["external_marks"]),
                    float(sm["total_marks"]),
                    internal_max=float(sm.get("internal_max") or 50.0),
                    external_max=float(sm.get("external_max") or 50.0),
                    max_marks=float(sm.get("max_marks") or 100.0),
                )
                sid = upsert_subject_in_cursor(
                    cur,
                    sm["branch"],
                    int(sm["semester"]),
                    sm["subject_code"],
                    sm["subject_name"],
                    is_cie_only=pf["is_cie_only"],
                    max_marks=float(sm.get("max_marks") or 100.0),
                )
                cur.execute(
                    "UPDATE subject_marks SET subject_id = %s, result_status = %s WHERE id = %s",
                    (sid, pf["status"], sm["id"]),
                )
    log_audit(
        session["role"],
        session["staff_id"],
        "VERIFY_MARKSHEET" if decision == "verify" else "REJECT_MARKSHEET",
        "marksheet",
        str(marksheet_id),
        remarks,
    )
    if decision == "verify":
        flash(f"Submission for {ms['usn']} marked as Verified.", "success")
    else:
        flash(f"Submission for {ms['usn']} returned for correction. The student can now edit and resubmit.", "warning")
    return redirect(url_for("staff_submission_detail", marksheet_id=marksheet_id))


@app.route("/staff/student")
@staff_required
def staff_student_lookup():
    usn = (request.args.get("usn") or "").strip().upper()
    if usn:
        return redirect(url_for("staff_individual_result", usn=usn))
    return render_template("staff/student_result.html", result=None, searched_usn="")


@app.route("/staff/student/<usn>")
@staff_required
def staff_individual_result(usn: str):
    clean_usn = usn.strip().upper()
    selected_sem = (request.args.get("semester") or "").strip()
    result = _fetch_individual_student_results(clean_usn, include_rejected=False)
    active_sem = int(selected_sem) if selected_sem.isdigit() else None
    if result and active_sem is not None:
        valid_sems = {b["semester"] for b in result["semester_summary"]}
        if active_sem not in valid_sems:
            active_sem = None
    return render_template(
        "staff/student_result.html",
        result=result,
        searched_usn=clean_usn,
        active_sem=active_sem,
    )


@app.route("/api/staff/subjects")
@staff_required
def api_staff_subjects():
    """Return available subject codes & names strictly filtered by department (branch) and semester."""
    branch = (request.args.get("branch") or "").strip().upper()
    semester = (request.args.get("semester") or "").strip()
    if branch not in BRANCH_MAP or not semester.isdigit() or not (1 <= int(semester) <= 8):
        return jsonify({"ok": True, "subjects": []})
    subjects = _fetch_available_subjects(branch, semester)
    return jsonify({"ok": True, "subjects": subjects})


@app.route("/staff/subject-results")
@staff_required
def staff_subject_results():
    branch = (request.args.get("branch") or "").strip().upper()
    semester = (request.args.get("semester") or "").strip()
    subject_code = (request.args.get("subject_code") or "").strip().upper()
    usn_search = (request.args.get("usn") or "").strip().upper()

    available_subjects = _fetch_available_subjects(branch, semester)
    rows, stats, subject_name = _fetch_subject_class_results(
        subject_code, semester=semester, branch=branch, usn_search=usn_search
    )

    return render_template(
        "staff/subject_results.html",
        subject_code=subject_code,
        subject_name=subject_name,
        rows=rows,
        stats=stats,
        available_subjects=available_subjects,
        filters={
            "semester": semester,
            "branch": branch,
            "usn": usn_search,
        },
    )


@app.route("/staff/subject-results/export/excel")
@staff_required
def staff_export_subject_excel():
    subject_code = (request.args.get("subject_code") or "").strip().upper()
    semester = (request.args.get("semester") or "").strip()
    branch = (request.args.get("branch") or "").strip().upper()
    usn_search = (request.args.get("usn") or "").strip().upper()

    if not subject_code or branch not in BRANCH_MAP or not semester.isdigit():
        flash("Please select a Department, Semester, and Subject before exporting.", "error")
        return redirect(url_for("staff_subject_results", branch=branch, semester=semester))

    rows, stats, subject_name = _fetch_subject_class_results(
        subject_code, semester=semester, branch=branch, usn_search=usn_search
    )
    if not rows:
        flash(f"No verified records found for '{subject_code}' in {branch} Semester {semester}.", "warning")
        return redirect(url_for("staff_subject_results", subject_code=subject_code, semester=semester, branch=branch))

    buf = generate_subject_excel(
        subject_code, subject_name, rows, stats, {"semester": semester, "branch": branch}
    )
    filename = f"UBDT_{branch}_Sem{semester}_{subject_code}_Verified_Results.xlsx"
    log_audit(session["role"], session["staff_id"], "EXPORT_EXCEL", "subject", subject_code, f"branch={branch}, sem={semester}, rows={len(rows)}")
    return send_file(
        buf,
        as_attachment=True,
        download_name=filename,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.route("/staff/subject-results/export/pdf")
@staff_required
def staff_export_subject_pdf():
    subject_code = (request.args.get("subject_code") or "").strip().upper()
    semester = (request.args.get("semester") or "").strip()
    branch = (request.args.get("branch") or "").strip().upper()
    usn_search = (request.args.get("usn") or "").strip().upper()

    if not subject_code or branch not in BRANCH_MAP or not semester.isdigit():
        flash("Please select a Department, Semester, and Subject before exporting.", "error")
        return redirect(url_for("staff_subject_results", branch=branch, semester=semester))

    rows, stats, subject_name = _fetch_subject_class_results(
        subject_code, semester=semester, branch=branch, usn_search=usn_search
    )
    if not rows:
        flash(f"No verified records found for '{subject_code}' in {branch} Semester {semester}.", "warning")
        return redirect(url_for("staff_subject_results", subject_code=subject_code, semester=semester, branch=branch))

    buf = generate_subject_pdf(
        subject_code, subject_name, rows, stats, {"semester": semester, "branch": branch}
    )
    filename = f"UBDT_{branch}_Sem{semester}_{subject_code}_Verified_Results.pdf"
    log_audit(session["role"], session["staff_id"], "EXPORT_PDF", "subject", subject_code, f"branch={branch}, sem={semester}, rows={len(rows)}")
    return send_file(buf, as_attachment=True, download_name=filename, mimetype="application/pdf")


# ---------------------------------------------------------------------------
# Authorized Admin — Staff Account Management
# ---------------------------------------------------------------------------

@app.route("/staff/manage-staff")
@admin_required
def manage_staff():
    accounts = query_all(
        "SELECT id, staff_id, name, department, email, role, is_active, created_by, created_at FROM staff ORDER BY role ASC, staff_id ASC"
    )
    return render_template("staff/manage_staff.html", accounts=accounts)


@app.route("/staff/manage-staff/create", methods=["POST"])
@admin_required
def manage_staff_create():
    staff_id = (request.form.get("staff_id") or "").strip().upper()
    name = " ".join((request.form.get("name") or "").split())
    department = " ".join((request.form.get("department") or "Electronics & Communication").split())
    email = (request.form.get("email") or "").strip() or None
    role = (request.form.get("role") or "staff").strip().lower()
    password = request.form.get("password") or ""

    if role not in ("staff", "admin"):
        role = "staff"

    errors = []
    if len(staff_id) < 3:
        errors.append("Staff Login ID must be at least 3 characters.")
    if len(name) < 2:
        errors.append("Full Name is required.")
    if len(password) < 6:
        errors.append("Password must be at least 6 characters.")
    if not errors and query_one("SELECT id FROM staff WHERE staff_id = %s", (staff_id,)):
        errors.append(f"Staff ID '{staff_id}' already exists.")

    if errors:
        for e in errors:
            flash(e, "error")
        return redirect(url_for("manage_staff"))

    execute_write(
        """
        INSERT INTO staff (staff_id, name, department, email, password_hash, role, is_active, created_by)
        VALUES (%s, %s, %s, %s, %s, %s, 1, %s)
        """,
        (staff_id, name, department, email, generate_password_hash(password), role, session["staff_id"]),
    )
    log_audit("admin", session["staff_id"], "CREATE_STAFF", "staff", staff_id, f"Role={role}")
    flash(f"Authorized {role} account '{staff_id}' created for {name}.", "success")
    return redirect(url_for("manage_staff"))


@app.route("/staff/manage-staff/<int:account_id>/toggle", methods=["POST"])
@admin_required
def manage_staff_toggle(account_id: int):
    acc = query_one("SELECT id, staff_id, is_active FROM staff WHERE id = %s", (account_id,))
    if not acc:
        abort(404)
    if acc["id"] == session["staff_pk"]:
        flash("You cannot deactivate your own active administrator account.", "error")
        return redirect(url_for("manage_staff"))
    new_state = 0 if acc["is_active"] else 1
    execute_write("UPDATE staff SET is_active = %s WHERE id = %s", (new_state, account_id))
    log_audit("admin", session["staff_id"], "TOGGLE_STAFF", "staff", acc["staff_id"], f"is_active={new_state}")
    flash(f"Account '{acc['staff_id']}' is now {'Active' if new_state else 'Inactive'}.", "success")
    return redirect(url_for("manage_staff"))


@app.route("/staff/manage-staff/<int:account_id>/reset-password", methods=["POST"])
@admin_required
def manage_staff_reset_password(account_id: int):
    acc = query_one("SELECT id, staff_id FROM staff WHERE id = %s", (account_id,))
    if not acc:
        abort(404)
    new_pw = request.form.get("new_password") or ""
    if len(new_pw) < 6:
        flash("New password must be at least 6 characters.", "error")
        return redirect(url_for("manage_staff"))
    execute_write(
        "UPDATE staff SET password_hash = %s WHERE id = %s",
        (generate_password_hash(new_pw), account_id),
    )
    log_audit("admin", session["staff_id"], "RESET_STAFF_PASSWORD", "staff", acc["staff_id"])
    flash(f"Password reset successfully for '{acc['staff_id']}'.", "success")
    return redirect(url_for("manage_staff"))


# ---------------------------------------------------------------------------
# Error Handlers
# ---------------------------------------------------------------------------

@app.errorhandler(404)
def not_found(e):
    return render_template("error.html", code=404, message="The requested page or record was not found."), 404


@app.errorhandler(413)
def file_too_large(e):
    flash("Uploaded file is too large. Maximum allowed size is 10 MB.", "error")
    return redirect(request.referrer or url_for("student_dashboard"))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=Config.PORT, debug=Config.DEBUG)
