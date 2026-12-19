"""End-to-end verification tests for UBDT Academic Results & OCR Portal."""
import io
import os
import re
import sys
from pathlib import Path

import pymupdf as fitz  # PyMuPDF
import openpyxl
import pytest
from PIL import Image, ImageDraw, ImageFont

# Ensure project root is importable
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


def _make_sample_marksheet_png(path: Path, usn="4UB24EC052", name="Rahul Sharma", sem=4, branch="Electronics & Communication"):
    """Generate a crisp synthetic VTU-style marksheet PNG for real Tesseract OCR testing."""
    img = Image.new("RGB", (1400, 900), "white")
    draw = ImageDraw.Draw(img)
    try:
        font_lg = ImageFont.truetype(r"C:\Windows\Fonts\arialbd.ttf", 28)
        font_md = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 24)
    except OSError:
        font_lg = ImageFont.load_default()
        font_md = ImageFont.load_default()

    y = 40
    draw.text((120, y), "VISVESVARAYA TECHNOLOGICAL UNIVERSITY, BELAGAVI", fill="black", font=font_lg)
    y += 46
    draw.text((120, y), "U.B.D.T. COLLEGE OF ENGINEERING, DAVANGERE", fill="black", font=font_lg)
    y += 65
    draw.text((80, y), f"USN : {usn}", fill="black", font=font_md)
    y += 40
    draw.text((80, y), f"Student Name : {name}", fill="black", font=font_md)
    y += 40
    draw.text((80, y), f"Semester : {sem}", fill="black", font=font_md)
    y += 40
    draw.text((80, y), f"Branch : {branch}", fill="black", font=font_md)
    y += 65
    draw.text((80, y), "Subject Code    Subject Name                           Internal  External  Total  Result", fill="black", font=font_md)
    y += 45
    rows = [
        ("BEC401", "Electromagnetics Theory", 42, 38, 80, "P"),
        ("BEC402", "Principles of Communication Systems", 45, 41, 86, "P"),
        ("BEC403", "Control Systems", 39, 36, 75, "P"),
        ("BECL404", "Communication Lab", 48, 46, 94, "P"),
    ]
    for code, sname, i_m, e_m, t_m, res in rows:
        line = f"{code:<12} {sname:<38} {i_m:>6} {e_m:>9} {t_m:>7} {res:>6}"
        draw.text((80, y), line, fill="black", font=font_md)
        y += 45

    img.save(str(path), format="PNG")


def _make_sample_marksheet_pdf(path: Path, usn="4UB24EC053", name="Sneha Patil", sem=4):
    """Generate a PDF marksheet to test PyMuPDF + Tesseract OCR integration."""
    doc = fitz.open()
    page = doc.new_page(width=620, height=480)
    lines = [
        "VISVESVARAYA TECHNOLOGICAL UNIVERSITY, BELAGAVI",
        "U.B.D.T. COLLEGE OF ENGINEERING, DAVANGERE",
        f"USN : {usn}",
        f"Student Name : {name}",
        f"Semester : {sem}",
        "Branch : Electronics & Communication",
        "",
        "BEC401   Electromagnetics Theory               40   34   74   P",
        "BEC402   Principles of Communication Systems   44   42   86   P",
    ]
    y = 50
    for line in lines:
        page.insert_text((40, y), line, fontsize=11, fontname="helv")
        y += 26
    doc.save(str(path))
    doc.close()


def _extract_csrf(html: str) -> str:
    m = re.search(r'name="_csrf_token"\s+value="([^"]+)"', html)
    assert m, "CSRF token not found in HTML response"
    return m.group(1)


@pytest.fixture()
def test_env(tmp_path):
    """Spin up Flask app against a fresh isolated test database and upload directory."""
    db_path = tmp_path / "test_ubdt.db"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()

    os.environ["DB_BACKEND"] = "sqlite"
    os.environ["SQLITE_PATH"] = str(db_path)

    import config as cfg_mod
    cfg_mod.Config.DB_BACKEND = "sqlite"
    cfg_mod.Config.SQLITE_PATH = str(db_path)
    cfg_mod.Config.UPLOAD_FOLDER = str(upload_dir)

    import db as db_mod
    db_mod.init_database(seed_admin=True)

    import app as app_mod
    app_mod.app.config["TESTING"] = True
    app_mod.app.config["UPLOAD_FOLDER"] = str(upload_dir)

    return app_mod.app, tmp_path


def test_real_ocr_png_and_pdf(tmp_path):
    """Verify real Tesseract OCR + Pytesseract + Pillow + PyMuPDF extraction."""
    from services.ocr_service import extract_marksheet_data

    png_path = tmp_path / "sample.png"
    _make_sample_marksheet_png(png_path)
    data = extract_marksheet_data(str(png_path))
    assert data["usn"] == "4UB24EC052"
    assert data["semester"] == 4
    assert data["branch"] == "EC"
    codes = {s["subject_code"] for s in data["subjects"]}
    assert "BEC401" in codes
    assert "BEC402" in codes
    assert data["total_subjects"] >= 3

    pdf_path = tmp_path / "sample.pdf"
    _make_sample_marksheet_pdf(pdf_path)
    pdf_data = extract_marksheet_data(str(pdf_path))
    assert pdf_data["usn"] == "4UB24EC053"
    assert pdf_data["branch"] == "EC"
    pdf_codes = {s["subject_code"] for s in pdf_data["subjects"]}
    assert "BEC401" in pdf_codes
    assert "BEC402" in pdf_codes


def test_full_student_staff_admin_workflow(test_env):
    """Verify registration, upload, OCR, correction, validation, lock, reject, resubmit, verify, analytics, exports."""
    app, tmp_path = test_env
    client = app.test_client()

    # 1. Public landing page renders cleanly
    r = client.get("/")
    assert r.status_code == 200
    assert b"U.B.D.T. College of Engineering" in r.data

    # 2. Student registration validation & success (Student 1: 4UB24EC052)
    csrf = _extract_csrf(client.get("/student/register").data.decode())
    # Mismatched password rejected
    r_bad = client.post(
        "/student/register",
        data={
            "_csrf_token": csrf,
            "usn": "4UB24EC052",
            "name": "Rahul Sharma",
            "semester": "4",
            "branch": "EC",
            "password": "Password123",
            "confirm_password": "DifferentPassword",
        },
        follow_redirects=True,
    )
    assert b"do not match" in r_bad.data

    # Valid registration
    r = client.post(
        "/student/register",
        data={
            "_csrf_token": csrf,
            "usn": "4UB24EC052",
            "name": "Rahul Sharma",
            "semester": "4",
            "branch": "EC",
            "password": "Password123",
            "confirm_password": "Password123",
        },
        follow_redirects=True,
    )
    assert b"Registration successful" in r.data

    # Login as Student 1
    csrf = _extract_csrf(client.get("/student/login").data.decode())
    r = client.post(
        "/student/login",
        data={"_csrf_token": csrf, "usn": "4ub24ec052", "password": "Password123"},
        follow_redirects=True,
    )
    assert b"Welcome back, Rahul Sharma" in r.data

    # Student cannot access staff dashboard
    r_unauth = client.get("/staff/dashboard", follow_redirects=False)
    assert r_unauth.status_code == 302

    # 3. Upload marksheet PNG
    png_path = tmp_path / "rahul_sem4.png"
    _make_sample_marksheet_png(png_path, usn="4UB24EC052", name="Rahul Sharma")
    csrf = _extract_csrf(client.get("/student/dashboard").data.decode())
    with open(png_path, "rb") as f:
        r_up = client.post(
            "/student/upload",
            data={"_csrf_token": csrf, "semester": "4", "marksheet": (f, "rahul_sem4.png")},
            content_type="multipart/form-data",
            follow_redirects=False,
        )
    assert r_up.status_code == 302
    ms_url = r_up.headers["Location"]
    ms_id = int(ms_url.rstrip("/").split("/")[-1])

    # 4. Run OCR extraction via endpoint
    csrf = _extract_csrf(client.get(ms_url).data.decode())
    r_ocr = client.post(f"/student/marksheet/{ms_id}/extract", headers={"X-CSRF-Token": csrf})
    assert r_ocr.status_code == 200
    ocr_json = r_ocr.get_json()
    assert ocr_json["ok"] is True
    assert ocr_json["data"]["total_subjects"] >= 3

    # 5. Invalid marks blocked from submission (max marks = 100 per subject)
    r_inv = client.post(
        f"/student/marksheet/{ms_id}/save",
        json={
            "action": "submit",
            "usn": "4UB24EC052",
            "student_name": "Rahul Sharma",
            "semester": 4,
            "branch": "EC",
            "subjects": [
                {"subject_code": "BEC401", "subject_name": "Electromagnetics", "internal_marks": 65, "external_marks": 40}
            ],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert r_inv.status_code == 400
    assert any("cannot exceed 100" in e for e in r_inv.get_json()["errors"])

    # 6. Save valid Draft first — verify staff CANNOT see Draft!
    r_draft = client.post(
        f"/student/marksheet/{ms_id}/save",
        json={
            "action": "draft",
            "usn": "4UB24EC052",
            "student_name": "Rahul Sharma",
            "semester": 4,
            "branch": "EC",
            "subjects": [
                {"subject_code": "BEC401", "subject_name": "Electromagnetics Theory", "internal_marks": 42, "internal_max": 50, "external_marks": 38, "external_max": 50},
                {"subject_code": "BEC402", "subject_name": "Communication Systems", "internal_marks": 45, "internal_max": 50, "external_marks": 41, "external_max": 50},
            ],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert r_draft.status_code == 200

    # Logout & login as Admin to verify Draft is hidden from staff dashboard
    client.post("/logout", data={"_csrf_token": csrf})
    csrf = _extract_csrf(client.get("/staff/login").data.decode())
    client.post("/staff/login", data={"_csrf_token": csrf, "staff_id": "ADMIN001", "password": os.environ.get("DEFAULT_ADMIN_PASSWORD", "Admin@UBDT2026")}, follow_redirects=True)
    assert client.get(f"/staff/submission/{ms_id}").status_code == 404
    assert client.get("/staff/subject-results?branch=EC&semester=4&subject_code=BEC401").status_code == 200
    assert b"No verified marks found" in client.get("/staff/subject-results?branch=EC&semester=4&subject_code=BEC401").data

    # Faculty dashboard shows exactly two summary cards (Total Registered Students & Total Uploaded Marksheets including Draft)
    dash_html = client.get("/staff/dashboard").data.decode()
    assert "Total Registered Students" in dash_html
    assert "Total Uploaded Marksheets" in dash_html
    assert dash_html.count('class="stat-label"') == 2
    assert "Pending Verification" not in dash_html

    # Admin creates an authorized Staff account
    csrf = _extract_csrf(client.get("/staff/manage-staff").data.decode())
    r_staff = client.post(
        "/staff/manage-staff/create",
        data={
            "_csrf_token": csrf,
            "staff_id": "STAFF01",
            "name": "Prof. Kavita Rao",
            "department": "Electronics & Communication",
            "email": "kavita@ubdtce.org",
            "role": "staff",
            "password": "StaffPassword1",
        },
        follow_redirects=True,
    )
    assert b"STAFF01" in r_staff.data
    client.post("/logout", data={"_csrf_token": csrf})

    # Log back in as Student 1 and SUBMIT corrected marks
    csrf = _extract_csrf(client.get("/student/login").data.decode())
    client.post("/student/login", data={"_csrf_token": csrf, "usn": "4UB24EC052", "password": "Password123"})
    csrf = _extract_csrf(client.get(ms_url).data.decode())
    r_sub = client.post(
        f"/student/marksheet/{ms_id}/save",
        json={
            "action": "submit",
            "usn": "4UB24EC052",
            "student_name": "Rahul Sharma",
            "semester": 4,
            "branch": "EC",
            "subjects": [
                {"subject_code": "BEC401", "subject_name": "Electromagnetics Theory", "internal_marks": 42, "internal_max": 50, "external_marks": 38, "external_max": 50},
                {"subject_code": "BEC402", "subject_name": "Communication Systems", "internal_marks": 45, "internal_max": 50, "external_marks": 41, "external_max": 50},
            ],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert r_sub.status_code == 200
    assert r_sub.get_json()["summary"]["overall_percentage"] == 83.0

    # Student MUST be locked out of editing submitted record
    r_lock = client.post(
        f"/student/marksheet/{ms_id}/save",
        json={"action": "draft", "usn": "4UB24EC052", "student_name": "Rahul Sharma", "semester": 4, "branch": "EC", "subjects": []},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_lock.status_code == 403
    client.post("/logout", data={"_csrf_token": csrf})

    # Register & submit Student 2 (4UB24EC053) for class analytics!
    csrf = _extract_csrf(client.get("/student/register").data.decode())
    client.post("/student/register", data={"_csrf_token": csrf, "usn": "4UB24EC053", "name": "Sneha Patil", "semester": "4", "branch": "EC", "password": "Password123", "confirm_password": "Password123"})
    csrf = _extract_csrf(client.get("/student/login").data.decode())
    client.post("/student/login", data={"_csrf_token": csrf, "usn": "4UB24EC053", "password": "Password123"})
    pdf_path = tmp_path / "sneha_sem4.pdf"
    _make_sample_marksheet_pdf(pdf_path)
    csrf = _extract_csrf(client.get("/student/dashboard").data.decode())
    with open(pdf_path, "rb") as f:
        r_up2 = client.post("/student/upload", data={"_csrf_token": csrf, "semester": "4", "marksheet": (f, "sneha_sem4.pdf")}, content_type="multipart/form-data", follow_redirects=False)
    ms2_id = int(r_up2.headers["Location"].rstrip("/").split("/")[-1])
    csrf = _extract_csrf(client.get(f"/student/marksheet/{ms2_id}").data.decode())
    client.post(
        f"/student/marksheet/{ms2_id}/save",
        json={
            "action": "submit",
            "usn": "4UB24EC053",
            "student_name": "Sneha Patil",
            "semester": 4,
            "branch": "EC",
            "subjects": [
                {"subject_code": "BEC401", "subject_name": "Electromagnetics Theory", "internal_marks": 48, "internal_max": 50, "external_marks": 46, "external_max": 50},
            ],
        },
        headers={"X-CSRF-Token": csrf},
    )
    client.post("/logout", data={"_csrf_token": csrf})

    # 7. Staff logs in (not admin!) -> verifies access restrictions, reviews, rejects, checks analytics & exports
    csrf = _extract_csrf(client.get("/staff/login").data.decode())
    r_sl = client.post("/staff/login", data={"_csrf_token": csrf, "staff_id": "STAFF01", "password": "StaffPassword1"}, follow_redirects=True)
    assert b"Prof. Kavita Rao" in r_sl.data
    # Regular staff cannot open admin Manage Staff page
    assert client.get("/staff/manage-staff", follow_redirects=False).status_code == 302

    # Reject Student 1 submission without reason fails
    csrf = _extract_csrf(client.get(f"/staff/submission/{ms_id}").data.decode())
    r_rej_bad = client.post(f"/staff/submission/{ms_id}/review", data={"_csrf_token": csrf, "decision": "reject", "remarks": ""}, follow_redirects=True)
    assert b"clear reason" in r_rej_bad.data

    # Reject with reason unlocks Student 1 editing
    r_rej = client.post(f"/staff/submission/{ms_id}/review", data={"_csrf_token": csrf, "decision": "reject", "remarks": "Please re-check BEC401 external marks."}, follow_redirects=True)
    assert b"Rejected / Correction Required" in r_rej.data

    # Verify Student 2 directly
    csrf = _extract_csrf(client.get(f"/staff/submission/{ms2_id}").data.decode())
    r_ver2 = client.post(f"/staff/submission/{ms2_id}/review", data={"_csrf_token": csrf, "decision": "verify", "remarks": "Verified."}, follow_redirects=True)
    assert b"Verified" in r_ver2.data
    client.post("/logout", data={"_csrf_token": csrf})

    # Student 1 corrects & resubmits
    csrf = _extract_csrf(client.get("/student/login").data.decode())
    client.post("/student/login", data={"_csrf_token": csrf, "usn": "4UB24EC052", "password": "Password123"})
    csrf = _extract_csrf(client.get(ms_url).data.decode())
    r_resub = client.post(
        f"/student/marksheet/{ms_id}/save",
        json={
            "action": "submit",
            "usn": "4UB24EC052",
            "student_name": "Rahul Sharma",
            "semester": 4,
            "branch": "EC",
            "subjects": [
                {"subject_code": "BEC401", "subject_name": "Electromagnetics Theory", "internal_marks": 42, "internal_max": 50, "external_marks": 40, "external_max": 50},
                {"subject_code": "BEC402", "subject_name": "Communication Systems", "internal_marks": 45, "internal_max": 50, "external_marks": 41, "external_max": 50},
            ],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert r_resub.status_code == 200
    client.post("/logout", data={"_csrf_token": csrf})

    # Staff checks Individual Result (4UB24EC052) & Subject-Wise Class Results (BEC401)
    csrf = _extract_csrf(client.get("/staff/login").data.decode())
    client.post("/staff/login", data={"_csrf_token": csrf, "staff_id": "STAFF01", "password": "StaffPassword1"})

    # Staff checks Individual Result (4UB24EC052) -> sees submitted marks + semester tabs
    r_ind = client.get("/staff/student/4UB24EC052")
    assert r_ind.status_code == 200
    assert b"Rahul Sharma" in r_ind.data
    assert b"BEC401" in r_ind.data
    assert b"84.00%" in r_ind.data
    assert b"Semester 4" in r_ind.data

    # BEFORE Student 1 is verified, official Subject-Wise report MUST include ONLY Verified Student 2 (94/100 = 94.00%)
    r_cls_pre = client.get("/staff/subject-results?branch=EC&semester=4&subject_code=BEC401")
    assert r_cls_pre.status_code == 200
    assert b"4UB24EC053" in r_cls_pre.data
    assert b"94.00%" in r_cls_pre.data
    assert b"1 unverified" in r_cls_pre.data
    assert b"88.00%" not in r_cls_pre.data

    # Verify Student 1 now (so BOTH 4UB24EC052 and 4UB24EC053 are Verified)
    csrf = _extract_csrf(client.get(f"/staff/submission/{ms_id}").data.decode())
    client.post(f"/staff/submission/{ms_id}/review", data={"_csrf_token": csrf, "decision": "verify", "remarks": "All marks verified."})

    # Verify OCR-vs-corrected comparison renders cleanly on detail page
    detail_html = client.get(f"/staff/submission/{ms_id}").data.decode()
    assert "OCR-Extracted vs Student-Corrected Marks" in detail_html

    # Official Subject-Wise report now includes BOTH verified students in ascending USN order
    r_cls = client.get("/staff/subject-results?branch=EC&semester=4&subject_code=BEC401")
    assert r_cls.status_code == 200
    cls_html = r_cls.data.decode()
    assert cls_html.index("4UB24EC052") < cls_html.index("4UB24EC053")
    assert "88.00%" in cls_html  # (82 + 94) / 200 * 100 = 88.00%
    assert "Sl. No." in cls_html and "Student Name" in cls_html and "Subject Code" in cls_html

    # Cross-department / cross-semester isolation: CS Sem 4 and EC Sem 3 MUST return empty!
    r_iso_dept = client.get("/api/staff/subjects?branch=CS&semester=4")
    assert r_iso_dept.get_json()["subjects"] == []
    r_iso_sem = client.get("/api/staff/subjects?branch=EC&semester=3")
    assert r_iso_sem.get_json()["subjects"] == []
    r_iso_ec4 = client.get("/api/staff/subjects?branch=EC&semester=4")
    assert {s["code"] for s in r_iso_ec4.get_json()["subjects"]} == {"BEC401", "BEC402"}

    # Test Excel Export (exact 8 columns: Sl. No., Student Name, USN, Subject Code, Subject Name, Internal, External, Total)
    r_xlsx = client.get("/staff/subject-results/export/excel?subject_code=BEC401&semester=4&branch=EC")
    assert r_xlsx.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r_xlsx.data))
    ws = wb.active
    assert "BEC401" in str(ws["A3"].value)
    assert ws["B7"].value == "Student Name"
    assert ws["C7"].value == "USN"
    assert ws["C8"].value == "4UB24EC052"
    assert ws["C9"].value == "4UB24EC053"

    # Test PDF Export
    r_pdf = client.get("/staff/subject-results/export/pdf?subject_code=BEC401&semester=4&branch=EC")
    assert r_pdf.status_code == 200
    assert r_pdf.data.startswith(b"%PDF")
    doc = fitz.open(stream=r_pdf.data, filetype="pdf")
    pdf_text = "\n".join(p.get_text("text") for p in doc)
    doc.close()
    assert "BEC401" in pdf_text
    assert "4UB24EC052" in pdf_text
    assert "4UB24EC053" in pdf_text


def test_student_delete_wrong_marksheet(test_env):
    """Students can delete Draft or Rejected marksheets (with file cleanup), but NOT Submitted/Verified ones."""
    app, tmp_path = test_env
    client = app.test_client()

    # Register & login Student A
    csrf = _extract_csrf(client.get("/student/register").data.decode())
    client.post(
        "/student/register",
        data={
            "_csrf_token": csrf,
            "usn": "4UB24EC060",
            "name": "Arjun Kumar",
            "semester": "4",
            "branch": "EC",
            "password": "Password123",
            "confirm_password": "Password123",
        },
    )
    csrf = _extract_csrf(client.get("/student/login").data.decode())
    client.post("/student/login", data={"_csrf_token": csrf, "usn": "4UB24EC060", "password": "Password123"})

    # Upload a wrong marksheet (Draft)
    wrong_png = tmp_path / "wrong.png"
    _make_sample_marksheet_png(wrong_png, usn="4UB24EC060", name="Arjun Kumar")
    csrf = _extract_csrf(client.get("/student/dashboard").data.decode())
    with open(wrong_png, "rb") as f:
        r_up = client.post(
            "/student/upload",
            data={"_csrf_token": csrf, "semester": "4", "marksheet": (f, "wrong.png")},
            content_type="multipart/form-data",
            follow_redirects=False,
        )
    ms_id = int(r_up.headers["Location"].rstrip("/").split("/")[-1])
    upload_dir = Path(app.config["UPLOAD_FOLDER"])
    assert len(list(upload_dir.glob("4UB24EC060_*"))) == 1

    # Delete button is visible on both dashboard and workspace
    dash_html = client.get("/student/dashboard").data.decode()
    assert f"/student/marksheet/{ms_id}/delete" in dash_html
    ws_html = client.get(f"/student/marksheet/{ms_id}").data.decode()
    assert "Delete Marksheet" in ws_html

    # Delete Draft -> succeeds and removes physical file
    csrf = _extract_csrf(dash_html)
    r_del = client.post(f"/student/marksheet/{ms_id}/delete", data={"_csrf_token": csrf}, follow_redirects=True)
    assert r_del.status_code == 200
    assert b"deleted successfully" in r_del.data
    assert len(list(upload_dir.glob("4UB24EC060_*"))) == 0
    assert client.get(f"/student/marksheet/{ms_id}").status_code == 404

    # Upload another, submit it, verify delete is BLOCKED
    with open(wrong_png, "rb") as f:
        r_up2 = client.post(
            "/student/upload",
            data={"_csrf_token": csrf, "semester": "4", "marksheet": (f, "correct.png")},
            content_type="multipart/form-data",
            follow_redirects=False,
        )
    ms2_id = int(r_up2.headers["Location"].rstrip("/").split("/")[-1])
    csrf = _extract_csrf(client.get(f"/student/marksheet/{ms2_id}").data.decode())
    client.post(
        f"/student/marksheet/{ms2_id}/save",
        json={
            "action": "submit",
            "usn": "4UB24EC060",
            "student_name": "Arjun Kumar",
            "semester": 4,
            "branch": "EC",
            "subjects": [
                {"subject_code": "BEC401", "subject_name": "Electromagnetics Theory", "internal_marks": 40, "internal_max": 50, "external_marks": 35, "external_max": 50},
            ],
        },
        headers={"X-CSRF-Token": csrf},
    )
    r_del_locked = client.post(f"/student/marksheet/{ms2_id}/delete", data={"_csrf_token": csrf}, follow_redirects=True)
    assert b"Cannot delete marksheet" in r_del_locked.data
    assert len(list(upload_dir.glob("4UB24EC060_*"))) == 1
    assert client.get(f"/student/marksheet/{ms2_id}").status_code == 200


def test_vtu_passing_criteria_and_ocr_quirks():
    """Verify VTU 2022/2018/CIE-only passing criteria and real-world VTU OCR parsing fixes."""
    from services.ocr_service import parse_marksheet_text
    from services.validation import evaluate_vtu_pass_fail

    # VTU 2022 scheme (50 CIE + 50 SEE: CIE>=20, SEE>=18, Total>=40)
    assert evaluate_vtu_pass_fail("BESCK204E", "Intro to C", 45, 18, 63)["is_pass"] is True
    assert evaluate_vtu_pass_fail("BEC401", "EM Theory", 45, 15, 60)["is_pass"] is False
    assert evaluate_vtu_pass_fail("BEC401", "EM Theory", 18, 30, 48)["is_pass"] is False
    assert evaluate_vtu_pass_fail("BEC401", "EM Theory", 20, 18, 38)["is_pass"] is False

    # VTU CIE-only activity courses (100 CIE, 0 SEE: Total>=40)
    assert evaluate_vtu_pass_fail("BSCK307", "Social Connect", 94, 0, 94)["is_pass"] is True
    assert evaluate_vtu_pass_fail("BYOK359", "Yoga", 80, 0, 80)["is_pass"] is True
    assert evaluate_vtu_pass_fail("BYOK359", "Yoga", 35, 0, 35)["is_pass"] is False

    # Real-world VTU OCR quirks observed in actual uploaded marksheets
    noisy_vtu = """
    University Seat Number : 4UB24EC052
    Student Name ; NAYANA
    Semester; 3
    BMATEC3_ | AV MATHEMATICS-III FOR 38 38 76 2026-03-03
    01 EC ENGINEERING
    BEC303 ELECTRONIC PRINCIPLES 41 38 719 2026-03-03
    BEC304._| NETWORK ANALYSIS 49 | 290/78 | oP 2026-03-03
    BSCK307 SOCIAL CONNECT AND 94 94 2026-03-03
    RESPONSIBILITY
    https://results.vtu.ac.in/D25J26Ecbcs/resultpage.php 1/2
    Nomenclature / Abbreviations
    """
    parsed = parse_marksheet_text(noisy_vtu)
    assert parsed["usn"] == "4UB24EC052"
    assert parsed["semester"] == 3
    by_code = {s["subject_code"]: s for s in parsed["subjects"]}
    assert "BMATEC301" in by_code
    assert by_code["BEC303"]["total_marks"] == 79
    assert by_code["BEC304"]["internal_marks"] == 49
    assert by_code["BEC304"]["external_marks"] == 29
    assert by_code["BEC304"]["total_marks"] == 78
    assert by_code["BSCK307"]["internal_marks"] == 94
    assert by_code["BSCK307"]["external_marks"] == 0
    assert by_code["BSCK307"]["is_cie_only"] is True
    assert "results.vtu.ac.in" not in by_code["BSCK307"]["subject_name"]


def test_duplicate_subject_block_and_fail_highlight(test_env):
    """Block duplicate subject submissions for the same student & semester, and highlight FAIL in faculty view."""
    app, tmp_path = test_env
    client = app.test_client()

    csrf = _extract_csrf(client.get("/student/register").data.decode())
    client.post(
        "/student/register",
        data={
            "_csrf_token": csrf,
            "usn": "4UB24EC070",
            "name": "Kiran Gowda",
            "semester": "4",
            "branch": "EC",
            "password": "Password123",
            "confirm_password": "Password123",
        },
    )
    csrf = _extract_csrf(client.get("/student/login").data.decode())
    client.post("/student/login", data={"_csrf_token": csrf, "usn": "4UB24EC070", "password": "Password123"})

    png_path = tmp_path / "kiran.png"
    _make_sample_marksheet_png(png_path, usn="4UB24EC070", name="Kiran Gowda")
    csrf = _extract_csrf(client.get("/student/dashboard").data.decode())
    with open(png_path, "rb") as f:
        ms1_id = int(client.post("/student/upload", data={"_csrf_token": csrf, "semester": "4", "marksheet": (f, "k1.png")}, content_type="multipart/form-data").headers["Location"].rstrip("/").split("/")[-1])
    with open(png_path, "rb") as f:
        ms2_id = int(client.post("/student/upload", data={"_csrf_token": csrf, "semester": "4", "marksheet": (f, "k2.png")}, content_type="multipart/form-data").headers["Location"].rstrip("/").split("/")[-1])

    # Submit first marksheet with one failed subject (SEE = 12 < 18) and one passed subject
    r1 = client.post(
        f"/student/marksheet/{ms1_id}/save",
        json={
            "action": "submit",
            "usn": "4UB24EC070",
            "student_name": "Kiran Gowda",
            "semester": 4,
            "branch": "EC",
            "subjects": [
                {"subject_code": "BEC401", "subject_name": "EM Theory", "internal_marks": 40, "external_marks": 12},
                {"subject_code": "BEC402", "subject_name": "Comm Systems", "internal_marks": 40, "external_marks": 35},
            ],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert r1.status_code == 200

    # Submitting a second marksheet with duplicate BEC401 in same Semester 4 MUST be blocked!
    r2 = client.post(
        f"/student/marksheet/{ms2_id}/save",
        json={
            "action": "submit",
            "usn": "4UB24EC070",
            "student_name": "Kiran Gowda",
            "semester": 4,
            "branch": "EC",
            "subjects": [
                {"subject_code": "BEC401", "subject_name": "EM Theory", "internal_marks": 42, "external_marks": 30},
            ],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert r2.status_code == 400
    assert any("Duplicate subject record" in e for e in r2.get_json()["errors"])

    # Faculty checks Individual Student Marks -> failed subject MUST be highlighted with FAIL
    client.post("/logout", data={"_csrf_token": csrf})
    csrf = _extract_csrf(client.get("/staff/login").data.decode())
    client.post("/staff/login", data={"_csrf_token": csrf, "staff_id": "ADMIN001", "password": os.environ.get("DEFAULT_ADMIN_PASSWORD", "Admin@UBDT2026")})
    html = client.get("/staff/student/4UB24EC070").data.decode()
    assert "row-fail" in html
    assert "FAIL" in html
    assert "External (SEE) 12" in html
