# U.B.D.T. College of Engineering, Davangere — Student Academic Marks Management Portal

A full-stack **VTU / UBDTCE** web portal built with **Flask**, **MySQL (PyMySQL)**, **Tesseract OCR / Pytesseract**, **Pillow**, **PyMuPDF**, **openpyxl**, and **ReportLab**.

## Key Features

### 1. Student Dashboard (Sidebar Navigation)
- **Registration & Login**: Register with Name, USN, Department, Semester, and Password (duplicate USN prevention + secure `Werkzeug` password hashing).
- **Upload & Manage Marksheets**: Upload VTU marksheets in **PDF, JPG, JPEG, or PNG** format (max 10 MB, validated by extension & magic bytes). Preview uploaded files inline. Delete wrong marksheets (Draft / Returned for Correction) and re-upload. Strict per-student ownership checks.
- **OCR Mark Extraction**: Extracts Student Name, USN, Semester, Subject Code, Subject Name, Internal Marks, External Marks, and Total Marks. Handles real-world VTU PDF OCR quirks (`Semester; 3`, split codes like `BMATEC3_ / 01`, slash-merged marks like `290/78`, CIE-only activity courses like `BSCK307`/`BYOK359`).
- **Correct OCR Errors & Submit**:
  - Original OCR-extracted data is stored separately in `marksheets.ocr_extracted_json`.
  - Corrected marks are saved to `subject_marks` **only after** the student verifies and saves/submits.
  - Strict validation (0–100 bounds, `Internal + External <= 100`, duplicate subject code check across the same student and semester).
  - Clear green confirmation message displayed upon submission.

### 2. Staff / Faculty Dashboard (Sidebar Navigation)
- **Dashboard Overview**: Displays **exactly two** dynamic summary cards retrieved from MySQL:
  1. **Total Registered Students**
  2. **Total Uploaded Marksheets**
- **Student Management**: Lists all registered students (Name, USN, Department, Semester) with search by name or USN and filters.
- **Subject-Wise Marks Management**:
  - Cascading **Department → Semester → Available Subjects** selector powered by `/api/staff/subjects`.
  - Strictly filters by department and semester so marks from different departments or semesters are never mixed.
  - Displays **only Verified** records, deduplicated per student, sorted in **ascending USN order**.
  - Exact 8-column table: **Sl. No., Student Name, USN, Subject Code, Subject Name, Internal Marks, External Marks, Total Marks**.
  - Automatically calculates and displays **Class Percentage** using:
    `Class Percentage = (Sum of all students' total marks / Maximum possible total marks of all students) × 100`
  - Unverified (`Submitted`) or incomplete records are excluded from official reports and class percentage calculations (with a clear notice and link to Verification).
  - Export verified reports to **Excel (`.xlsx`)** or **PDF (`.pdf`)**.
- **Individual Student Marks**:
  - Search by student USN.
  - Switch between semesters with interactive semester tabs.
  - Displays Internal, External, and Total marks per subject.
  - Clearly highlights failed subjects in red based on **VTU passing criteria**:
    - VTU 2022/2021 scheme (50 CIE + 50 SEE): Internal ≥ 20, External ≥ 18, Total ≥ 40
    - VTU 2018/2017 scheme (40 CIE + 60 SEE): Internal ≥ 16, External ≥ 21, Total ≥ 40
    - VTU CIE-only / activity courses (100 CIE): Total ≥ 40
- **Verification**:
  - Side-by-side uploaded marksheet viewer and structured marks.
  - **OCR-Extracted vs Student-Corrected Marks** comparison highlighting any edited, added, or removed entries.
  - Approve (`Verify`) or Reject (`Reject & Request Correction` with mandatory remarks).

## Database Changes & Migration
- Added normalized **`subjects`** table keyed by `(branch, semester, subject_code)`.
- Added **`subject_marks.subject_id`** (FK → `subjects.id`) and **`subject_marks.result_status`** (`PASS` / `FAIL`).
- Added composite indexes on `(branch, semester, status)`, `(student_id, semester)`, `(branch, semester, subject_code)`, and `(student_id, semester, subject_code)`.
- Migration script: [`migrations/001_add_subjects_and_result_status.sql`](migrations/001_add_subjects_and_result_status.sql)
- Safe, idempotent migration & backfill command (preserves all existing data):
  ```powershell
  python init_db.py
  ```

## How to Run in VS Code (Windows / PowerShell)

1. Open the folder `ubdt_results_portal` in VS Code and open the integrated terminal (`Ctrl+~`).
2. Install dependencies (if not already installed):
   ```powershell
   pip install -r requirements.txt
   ```
3. Ensure `.env` has your MySQL credentials (`MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DB`).
4. Run the idempotent schema setup / migration:
   ```powershell
   python init_db.py
   ```
   - Default Admin ID: `ADMIN001` (password set via `DEFAULT_ADMIN_PASSWORD` in `.env`, default `Admin@UBDT2026`).
5. Optional — create a faculty account via CLI (or log in as Admin → **Manage Staff**):
   ```powershell
   python create_staff.py --staff-id STAFF001 --name "Prof. Rajesh Kumar" --department "Electronics & Communication"
   ```
6. Start the server:
   ```powershell
   python app.py
   ```
   Open **http://127.0.0.1:5000** in your browser.

## Running Automated Tests
```powershell
python -m pytest -v
```
Tests run against an isolated temporary SQLite database and execute real Tesseract OCR, Pillow, PyMuPDF, openpyxl, and ReportLab pipelines without modifying your MySQL database.
