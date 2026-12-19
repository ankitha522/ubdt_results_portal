import os
import secrets
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _detect_tesseract_cmd() -> str:
    env_cmd = os.getenv("TESSERACT_CMD", "").strip()
    if env_cmd and Path(env_cmd).exists():
        return env_cmd
    candidates = [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        "/usr/bin/tesseract",
        "/usr/local/bin/tesseract",
    ]
    for path in candidates:
        if Path(path).exists():
            return path
    return "tesseract"


BRANCHES = [
    ("EC", "Electronics & Communication Engineering"),
    ("CS", "Computer Science & Engineering"),
    ("IS", "Information Science & Engineering"),
    ("ME", "Mechanical Engineering"),
    ("CV", "Civil Engineering"),
    ("EE", "Electrical & Electronics Engineering"),
    ("AI", "Artificial Intelligence & Machine Learning"),
    ("IP", "Industrial & Production Engineering"),
]

BRANCH_MAP = dict(BRANCHES)
BRANCH_ALIASES = {
    "ECE": "EC",
    "EC": "EC",
    "E&C": "EC",
    "ELECTRONICS AND COMMUNICATION": "EC",
    "ELECTRONICS & COMMUNICATION": "EC",
    "CSE": "CS",
    "CS": "CS",
    "COMPUTER SCIENCE": "CS",
    "ISE": "IS",
    "IS": "IS",
    "INFORMATION SCIENCE": "IS",
    "ME": "ME",
    "MECH": "ME",
    "MECHANICAL": "ME",
    "CV": "CV",
    "CE": "CV",
    "CIVIL": "CV",
    "EE": "EE",
    "EEE": "EE",
    "ELECTRICAL": "EE",
    "AI": "AI",
    "AIML": "AI",
    "AI&ML": "AI",
    "ARTIFICIAL INTELLIGENCE": "AI",
    "IP": "IP",
    "IPE": "IP",
    "INDUSTRIAL": "IP",
}

SEMESTERS = [1, 2, 3, 4, 5, 6, 7, 8]

STATUS_DRAFT = "Draft"
STATUS_SUBMITTED = "Submitted"
STATUS_VERIFIED = "Verified"
STATUS_REJECTED = "Rejected / Correction Required"
ALL_STATUSES = [STATUS_DRAFT, STATUS_SUBMITTED, STATUS_VERIFIED, STATUS_REJECTED]
STAFF_VISIBLE_STATUSES = [STATUS_SUBMITTED, STATUS_VERIFIED, STATUS_REJECTED]
INDIVIDUAL_VISIBLE_STATUSES = [STATUS_SUBMITTED, STATUS_VERIFIED]
OFFICIAL_RESULT_STATUSES = [STATUS_VERIFIED]
RESULT_COUNTED_STATUSES = [STATUS_SUBMITTED, STATUS_VERIFIED]

# VTU CIE-only / activity course prefixes (100 CIE + 0 SEE, no external exam)
CIE_ONLY_SUBJECT_PREFIXES = ("BYOK", "BSCK", "BPEK", "BNSK", "BIKS", "BMUS", "BKSK")


class Config:
    SECRET_KEY = os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32)
    DEBUG = os.getenv("FLASK_DEBUG", "0") == "1"
    PORT = int(os.getenv("PORT", "5000"))

    # Database config (MySQL is the primary and default backend)
    DB_BACKEND = os.getenv("DB_BACKEND", "mysql").strip().lower()
    MYSQL_HOST = os.getenv("MYSQL_HOST", "127.0.0.1")
    MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
    MYSQL_USER = os.getenv("MYSQL_USER", "root")
    MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
    MYSQL_DB = os.getenv("MYSQL_DB", "ubdt_results_portal")

    # Optional test-only SQLite path (used only by automated tests when DB_BACKEND=sqlite)
    SQLITE_PATH = os.getenv("SQLITE_PATH", str(BASE_DIR / "test_ubdt.db"))

    # File upload settings
    UPLOAD_FOLDER = str(BASE_DIR / "uploads")
    ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "pdf"}
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024  # 10 MB

    # OCR
    TESSERACT_CMD = _detect_tesseract_cmd()

    # Session security
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 4  # 4 hours

    # Default admin bootstrap
    DEFAULT_ADMIN_ID = os.getenv("DEFAULT_ADMIN_ID", "ADMIN001")
    DEFAULT_ADMIN_NAME = os.getenv("DEFAULT_ADMIN_NAME", "System Administrator")
    DEFAULT_ADMIN_PASSWORD = os.getenv("DEFAULT_ADMIN_PASSWORD", "Admin@UBDT2026")
