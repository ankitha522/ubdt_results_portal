"""Strict validation and authoritative recalculation (fixed Maximum Marks = 100 per subject)."""
import re
from typing import Dict, List, Tuple

from config import BRANCH_MAP, CIE_ONLY_SUBJECT_PREFIXES

USN_REGEX = re.compile(r"^[1-4][A-Z]{2}\d{2}[A-Z]{2,3}\d{2,3}$")
SUBJECT_CODE_REGEX = re.compile(r"^[A-Z0-9]{4,15}$")
FIXED_MAX_MARKS = 100.0

CIE_ONLY_NAME_KEYWORDS = (
    "YOGA",
    "SOCIAL CONNECT",
    "PHYSICAL EDUCATION",
    "NATIONAL SERVICE SCHEME",
    "NSS",
    "SPORTS",
    "CULTURAL",
    "INTERNSHIP",
    "MUSIC",
    "BALAKE KANNADA",
    "SAMSKRUTHIKA KANNADA",
)


def is_cie_only_subject(
    subject_code: str,
    subject_name: str = "",
    internal_marks: float = 0.0,
    external_marks: float = 0.0,
    external_max: float = 50.0,
) -> bool:
    """Detect VTU 100%-CIE activity / audit / non-credit courses with no SEE exam."""
    code = (subject_code or "").strip().upper()
    name = (subject_name or "").strip().upper()
    if external_max == 0:
        return True
    if any(code.startswith(pfx) for pfx in CIE_ONLY_SUBJECT_PREFIXES):
        return True
    if float(external_marks) == 0 and float(internal_marks) > 50:
        return True
    if float(external_marks) == 0 and any(kw in name for kw in CIE_ONLY_NAME_KEYWORDS):
        return True
    return False


def evaluate_vtu_pass_fail(
    subject_code: str,
    subject_name: str,
    internal_marks: float,
    external_marks: float,
    total_marks: float,
    internal_max: float = 50.0,
    external_max: float = 50.0,
    max_marks: float = 100.0,
) -> Dict:
    """
    Evaluate PASS/FAIL under applicable VTU passing criteria:
    - VTU 2022/2021 scheme (50 CIE + 50 SEE): CIE >= 20, SEE >= 18, Total >= 40.
    - VTU 2018/2017 scheme (40 CIE + 60 SEE): CIE >= 16, SEE >= 21, Total >= 40.
    - VTU CIE-only / activity courses (100 CIE, no SEE): Total >= 40 (CIE >= 40).
    """
    code = (subject_code or "").strip().upper()
    cie = float(internal_marks or 0.0)
    see = float(external_marks or 0.0)
    tot = float(total_marks or 0.0)
    cie_only = is_cie_only_subject(code, subject_name, cie, see, external_max=float(external_max or 50.0))

    reasons: List[str] = []
    if cie_only:
        min_cie, min_see, min_total = 40.0, 0.0, 40.0
        if tot < min_total:
            reasons.append(f"Total {tot:g} < {min_total:g}")
    elif code.startswith(("17", "18")) or float(internal_max or 50.0) == 40.0:
        min_cie, min_see, min_total = 16.0, 21.0, 40.0
        if cie < min_cie:
            reasons.append(f"Internal (CIE) {cie:g} < {min_cie:g}")
        if see < min_see:
            reasons.append(f"External (SEE) {see:g} < {min_see:g}")
        if tot < min_total:
            reasons.append(f"Total {tot:g} < {min_total:g}")
    else:
        min_cie, min_see, min_total = 20.0, 18.0, 40.0
        if cie < min_cie:
            reasons.append(f"Internal (CIE) {cie:g} < {min_cie:g}")
        if see < min_see:
            reasons.append(f"External (SEE) {see:g} < {min_see:g}")
        if tot < min_total:
            reasons.append(f"Total {tot:g} < {min_total:g}")

    is_pass = len(reasons) == 0
    return {
        "is_pass": is_pass,
        "status": "PASS" if is_pass else "FAIL",
        "reasons": reasons,
        "reason_text": "; ".join(reasons) if reasons else "Meets VTU passing criteria",
        "is_cie_only": cie_only,
        "min_internal": min_cie,
        "min_external": min_see,
        "min_total": min_total,
    }


def validate_usn(usn: str) -> bool:
    return bool(USN_REGEX.match((usn or "").strip().upper()))


def _to_float(val, label: str) -> Tuple[float, str]:
    if val is None or str(val).strip() == "":
        return 0.0, f"{label} is required."
    try:
        num = float(str(val).strip())
    except ValueError:
        return 0.0, f"{label} must be a valid number."
    if num != num:  # NaN check
        return 0.0, f"{label} must be a valid number."
    return num, ""


def validate_and_recalculate_submission(
    metadata: Dict,
    rows: List[Dict],
    strict: bool = True,
) -> Tuple[Dict, List[Dict], List[str]]:
    """
    Validate student metadata & subject-wise marks assuming Maximum Marks = 100 for every subject.
    Total = Internal + External (must be between 0 and 100).
    Percentage = (Total / 100) * 100.
    Returns (clean_metadata, clean_subjects, errors).
    """
    errors: List[str] = []

    usn = (metadata.get("usn") or "").strip().upper()
    student_name = re.sub(r"\s+", " ", (metadata.get("student_name") or "").strip())
    branch = (metadata.get("branch") or "").strip().upper()
    semester_raw = metadata.get("semester")

    if strict and not usn:
        errors.append("Student USN is required.")
    elif usn and not validate_usn(usn):
        errors.append(f"Invalid USN format '{usn}'. Example valid USN: 4UB24EC052.")

    if strict and len(student_name) < 2:
        errors.append("Student Name is required (at least 2 characters).")

    try:
        semester = int(semester_raw) if str(semester_raw).strip() != "" else 0
    except (ValueError, TypeError):
        semester = 0
    if semester < 1 or semester > 8:
        if strict or semester_raw not in (None, ""):
            errors.append("Semester must be between 1 and 8.")

    if strict and branch not in BRANCH_MAP:
        errors.append("Please select a valid Branch.")
    elif branch and branch not in BRANCH_MAP:
        errors.append(f"Unknown Branch code '{branch}'.")

    clean_subjects: List[Dict] = []
    seen_codes = set()

    for idx, row in enumerate(rows, start=1):
        code = (row.get("subject_code") or "").strip().upper()
        name = re.sub(r"\s+", " ", (row.get("subject_name") or "").strip())
        internal_raw = row.get("internal_marks")
        external_raw = row.get("external_marks")

        # Skip totally blank rows
        if (
            not code
            and not name
            and str(internal_raw or "").strip() == ""
            and str(external_raw or "").strip() == ""
        ):
            continue

        row_prefix = f"Row {idx} ({code})" if code else f"Row {idx}"

        if not code:
            errors.append(f"{row_prefix}: Subject Code is required.")
        elif not SUBJECT_CODE_REGEX.match(code):
            errors.append(f"{row_prefix}: Subject Code must be 4-15 alphanumeric characters (e.g. BEC401).")
        elif code in seen_codes:
            errors.append(f"{row_prefix}: Duplicate Subject Code '{code}'.")
        else:
            seen_codes.add(code)

        if strict and len(name) < 2:
            errors.append(f"{row_prefix}: Subject Name is required.")

        internal_val, err_i = _to_float(internal_raw, f"{row_prefix} Internal Marks")
        external_val, err_e = _to_float(external_raw, f"{row_prefix} External Marks")

        if strict:
            if err_i:
                errors.append(err_i)
            if err_e:
                errors.append(err_e)
        else:
            if err_i and str(internal_raw or "").strip() != "":
                errors.append(err_i)
            if err_e and str(external_raw or "").strip() != "":
                errors.append(err_e)

        if not err_i and (internal_val < 0 or internal_val > FIXED_MAX_MARKS):
            errors.append(f"{row_prefix}: Internal Marks ({internal_val:g}) must be between 0 and 100.")
        if not err_e and (external_val < 0 or external_val > FIXED_MAX_MARKS):
            errors.append(f"{row_prefix}: External Marks ({external_val:g}) must be between 0 and 100.")

        total_val = round(internal_val + external_val, 2)
        if not err_i and not err_e and total_val > FIXED_MAX_MARKS:
            errors.append(f"{row_prefix}: Total Marks ({total_val:g}) cannot exceed 100.")

        pct = round((total_val / FIXED_MAX_MARKS) * 100.0, 2)
        cie_only = is_cie_only_subject(code, name, internal_val, external_val)
        i_max = 100.0 if cie_only else 50.0
        e_max = 0.0 if cie_only else 50.0
        pf = evaluate_vtu_pass_fail(
            code, name, internal_val, external_val, total_val,
            internal_max=i_max, external_max=e_max, max_marks=FIXED_MAX_MARKS,
        )

        clean_subjects.append(
            {
                "subject_code": code,
                "subject_name": name,
                "internal_marks": round(internal_val, 2),
                "internal_max": i_max,
                "external_marks": round(external_val, 2),
                "external_max": e_max,
                "total_marks": total_val,
                "max_marks": FIXED_MAX_MARKS,
                "percentage": pct,
                "is_cie_only": pf["is_cie_only"],
                "result_status": pf["status"],
            }
        )

    if strict and len(clean_subjects) == 0:
        errors.append("At least one valid subject with marks is required before submission.")

    total_subjects = len(clean_subjects)
    grand_total = round(sum(s["total_marks"] for s in clean_subjects), 2)
    grand_max = round(total_subjects * FIXED_MAX_MARKS, 2)
    overall_pct = round((grand_total / grand_max) * 100.0, 2) if grand_max > 0 else 0.0

    clean_meta = {
        "usn": usn,
        "student_name": student_name,
        "semester": semester or 1,
        "branch": branch,
        "total_subjects": total_subjects,
        "grand_total_marks": grand_total,
        "grand_max_marks": grand_max,
        "overall_percentage": overall_pct,
    }
    return clean_meta, clean_subjects, errors
