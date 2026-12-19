"""High-Accuracy VTU Marksheet OCR Engine (PyMuPDF, Pillow, Tesseract Table-Cell & Digits-Only Recovery).

Primary pipeline for scanned PDFs & images:
1. Header-anchored column detection using Tesseract PSM 11 bounding boxes (captures shaded AND unshaded rows).
2. Exact row-band reconstruction for wrapped subject codes & multi-line subject names (zero cross-row bleed).
3. Targeted cell-crop digits-only OCR (`--psm 7` with numeric whitelist) for any missing or inconsistent mark cell.
4. Seamless fallback to fast digital PDF text extraction (PyMuPDF) and PSM 6/4 line parsing for non-tabular sheets.

Note: Student identity (Name, USN, Department) is NEVER overwritten from OCR in the portal workflow.
"""
import io
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pymupdf as fitz  # PyMuPDF
import pytesseract
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from pytesseract import Output

from config import BRANCH_ALIASES, BRANCH_MAP, Config
from services.validation import evaluate_vtu_pass_fail, is_cie_only_subject

pytesseract.pytesseract.tesseract_cmd = Config.TESSERACT_CMD

FIXED_MAX_MARKS = 100.0

# Patterns
USN_PATTERN = re.compile(r"\b([1-4][A-Z]{2}\d{2}[A-Z]{2,3}\d{2,3})\b")
USN_LABELED_PATTERN = re.compile(
    r"(?:USN|University\s*Seat\s*Number|Seat\s*No\.?)\s*[:;\-=]?\s*([A-Z0-9\s]{8,14})",
    re.IGNORECASE,
)
SUBJECT_CODE_PATTERN = re.compile(
    r"^((?:[12]\d[A-Z]{2,4}\d{2,3}[A-Z]?)|(?:[A-Z]{2,6}\d{3}[A-Z]?))$"
)
SUBJECT_CODE_PREFIX_PATTERN = re.compile(r"^[A-Z]{2,6}\d{1,2}_?$")
SUBJECT_LINE_START = re.compile(
    r"^\s*(?:\d{1,2}[\.\)]\s+)?\|?\s*((?:[12]\d[A-Z]{2,4}\d{2,3}[A-Z]?)|(?:[A-Z]{2,6}\d{3}[A-Z]?))[\s_.:\-|,]+(.+)$"
)
SPLIT_SUBJECT_CODE_LINE = re.compile(r"^\s*\|?\s*([A-Z]{2,6}\d{1,2})_\s*[|\s]+(.+)$")
SPLIT_CODE_NEXT_DIGITS = re.compile(r"^\s*(\d{1,2}[A-Z]?)\s+(.+)$")

ORDINAL_SEM_MAP = {
    "FIRST": 1, "1ST": 1, "I": 1,
    "SECOND": 2, "2ND": 2, "II": 2,
    "THIRD": 3, "3RD": 3, "III": 3,
    "FOURTH": 4, "4TH": 4, "IV": 4,
    "FIFTH": 5, "5TH": 5, "V": 5,
    "SIXTH": 6, "6TH": 6, "VI": 6,
    "SEVENTH": 7, "7TH": 7, "VII": 7,
    "EIGHTH": 8, "8TH": 8, "VIII": 8,
}

HEADER_SKIP_WORDS = {
    "SUBJECT", "CODE", "INTERNAL", "EXTERNAL", "TOTAL", "RESULT", "MARKS",
    "MAX", "MIN", "CREDITS", "GRADE", "ANNOUNCED", "UNIVERSITY", "SEMESTER",
    "VISVESVARAYA", "TECHNOLOGICAL", "DAVANGERE", "BELAGAVI", "COLLEGE",
}

TABLE_STOP_PATTERNS = re.compile(
    r"(?:nomenclature|abbreviations|note\s*:|withheld|registrar|evaluation|sd\s*/\-|"
    r"cie\s+not\s+available|see\s+not\s+available|woshedeo|soreweoried|woabsdeo|"
    r"grand\s+total|sgpa|cgpa|38o/\-|https?://|results\.vtu\.ac\.in)",
    re.IGNORECASE,
)

PAGE_NOISE_PATTERNS = re.compile(
    r"(?:vtu\s+result\s+\d{4}|visvesvaraya\s+technological|^\s*\d{1,2}/\d{1,2}\s*$|"
    r"^\s*\d{1,2}/\d{1,2}/\d{2,4}|updated\s+on|subject\s+name|internal\s+marks)",
    re.IGNORECASE,
)

NOISE_LINE_PATTERN = re.compile(r"^[\s|_\-=~:;.,/\\(){}\[\]*#+0-9]+$")


# ---------------------------------------------------------------------------
# Image Preparation & Cell OCR Helpers
# ---------------------------------------------------------------------------

def preprocess_image(image: Image.Image) -> Image.Image:
    """Fast Pillow preprocessing tailored for Tesseract OCR accuracy on marksheets."""
    image = ImageOps.exif_transpose(image)
    gray = image.convert("L")
    w, h = gray.size
    if w < 1800:
        scale = min(2.2, 2200.0 / max(w, 1))
        gray = gray.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    elif w > 3000:
        scale = 2600.0 / w
        gray = gray.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    gray = ImageOps.autocontrast(gray, cutoff=0.5)
    return gray


def _ocr_pil_image(img: Image.Image, psm: int = 6) -> str:
    processed = preprocess_image(img)
    processed = ImageEnhance.Contrast(processed).enhance(1.4)
    processed = processed.filter(ImageFilter.SHARPEN)
    config = f"--oem 3 --psm {psm} -c preserve_interword_spaces=1"
    return pytesseract.image_to_string(processed, lang="eng", config=config)


def _strip_border_strips(crop: Image.Image) -> Image.Image:
    """Whiten dark vertical/horizontal table border lines inside a cropped cell."""
    g = crop.convert("L")
    w, h = g.size
    if w < 6 or h < 6:
        return g
    px = g.load()
    # Whiten nearly-full-height dark vertical lines
    for x in range(w):
        dark = sum(1 for y in range(h) if px[x, y] < 165)
        if dark > h * 0.65:
            for y in range(h):
                px[x, y] = 255
    # Whiten nearly-full-width dark horizontal lines
    for y in range(h):
        dark = sum(1 for x in range(w) if px[x, y] < 165)
        if dark > w * 0.65:
            for x in range(w):
                px[x, y] = 255
    return g


def _ocr_cell_number(gray_img: Image.Image, box: Tuple[int, int, int, int]) -> Optional[float]:
    """Crop a single numeric table cell and run digits-only Tesseract OCR."""
    iw, ih = gray_img.size
    x1, y1, x2, y2 = max(0, int(box[0])), max(0, int(box[1])), min(iw, int(box[2])), min(ih, int(box[3]))
    if x2 - x1 < 10 or y2 - y1 < 10:
        return None
    crop = gray_img.crop((x1, y1, x2, y2))
    crop = _strip_border_strips(crop)
    crop = ImageOps.autocontrast(crop, cutoff=0.5)
    # Trim blank top/bottom whitespace slightly by focusing non-white ink, then pad cleanly
    # Upscale small crops for crisp Tesseract digit recognition
    cw, ch = crop.size
    if ch < 70:
        s = min(3.0, 90.0 / max(ch, 1))
        crop = crop.resize((int(cw * s), int(ch * s)), Image.Resampling.LANCZOS)
    padded = ImageOps.expand(crop, border=16, fill=255)
    padded = ImageEnhance.Contrast(padded).enhance(1.6)
    cfg = "--oem 3 --psm 7 -c tessedit_char_whitelist=0123456789"
    txt = pytesseract.image_to_string(padded, lang="eng", config=cfg).strip()
    digits = re.sub(r"[^0-9]", "", txt)
    if digits and len(digits) <= 3:
        val = float(digits)
        if 0 <= val <= 100:
            return val
    # Retry with PSM 8 (single word) + binary threshold
    bimg = padded.point(lambda p: 255 if p > 185 else 0)
    txt2 = pytesseract.image_to_string(bimg, lang="eng", config="--oem 3 --psm 8 -c tessedit_char_whitelist=0123456789").strip()
    digits2 = re.sub(r"[^0-9]", "", txt2)
    if digits2 and len(digits2) <= 3:
        val2 = float(digits2)
        if 0 <= val2 <= 100:
            return val2
    return None


def _ocr_cell_text(gray_img: Image.Image, box: Tuple[int, int, int, int], psm: int = 6, whitelist: str = "") -> str:
    """Crop a single text table cell (code/name) and run Tesseract OCR."""
    iw, ih = gray_img.size
    x1, y1, x2, y2 = max(0, int(box[0])), max(0, int(box[1])), min(iw, int(box[2])), min(ih, int(box[3]))
    if x2 - x1 < 12 or y2 - y1 < 10:
        return ""
    crop = _strip_border_strips(gray_img.crop((x1, y1, x2, y2)))
    crop = ImageOps.autocontrast(crop, cutoff=0.5)
    cw, ch = crop.size
    if ch < 65:
        s = min(2.5, 80.0 / max(ch, 1))
        crop = crop.resize((int(cw * s), int(ch * s)), Image.Resampling.LANCZOS)
    padded = ImageOps.expand(crop, border=14, fill=255)
    cfg = f"--oem 3 --psm {psm}"
    if whitelist:
        cfg += f" -c tessedit_char_whitelist={whitelist}"
    return pytesseract.image_to_string(padded, lang="eng", config=cfg).strip()


def _parse_int_mark_token(tok: str) -> Optional[float]:
    """Parse a clean numeric mark token (0..100), fixing single-char OCR confusions."""
    t = tok.strip(".,;:-_[](){}|/\\")
    if not t:
        return None
    if re.match(r"^\d{1,3}$", t):
        v = float(t)
        if 0 <= v <= 100:
            return v
        # Pipe misread as trailing 0 (290 -> 29) or '1' inside 2-digit total (719 -> 79)
        if 100 < v <= 999:
            iv = int(v)
            if iv % 10 == 0 and (iv // 10) <= 100:
                return float(iv // 10)
            s = str(iv)
            if len(s) == 3 and s[1] == "1":
                return float(s[0] + s[2])
        return None
    # Common 2-char OCR confusions in mark cells: AT->47, Al->41, 4]->41, 7\->71, O->0, l/I->1, S->5, B->8
    mapped = (
        t.upper()
        .replace("]", "1")
        .replace("[", "1")
        .replace("\\", "1")
        .replace("!", "1")
        .replace("L", "1")
        .replace("I", "1")
        .replace("O", "0")
        .replace("A", "4")
        .replace("T", "7")
        .replace("S", "5")
        .replace("B", "8")
        .replace("G", "6")
        .replace("Z", "2")
    )
    if re.match(r"^\d{1,2}$", mapped):
        v = float(mapped)
        if 0 <= v <= 100:
            return v
    return None


def _clean_num(val: float):
    return int(val) if float(val).is_integer() else round(val, 2)


# ---------------------------------------------------------------------------
# Stage 1 & 2: Header-Anchored Table-Cell OCR (PSM 11 + Digits-Only Crop)
# ---------------------------------------------------------------------------

def _get_psm11_words(gray_img: Image.Image) -> List[Dict]:
    data = pytesseract.image_to_data(
        gray_img, lang="eng", config="--oem 3 --psm 11", output_type=Output.DICT
    )
    iw, ih = gray_img.size
    words: List[Dict] = []
    for i in range(len(data["text"])):
        txt = (data["text"][i] or "").strip()
        conf_raw = str(data["conf"][i])
        conf = int(conf_raw) if conf_raw.lstrip("-").isdigit() else -1
        if not txt or conf < 10:
            continue
        if re.match(r"^[|\\/_—–\-=~]+$", txt):
            continue
        x, y, bw, bh = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        if bh > 120 or bw > iw * 0.72:
            continue
        words.append({
            "text": txt,
            "x": x,
            "y": y,
            "w": bw,
            "h": bh,
            "x2": x + bw,
            "y2": y + bh,
            "cy": y + bh / 2.0,
            "cx": x + bw / 2.0,
            "conf": conf,
        })
    return words


def _reconstruct_lines_from_words(words: List[Dict]) -> List[List[Dict]]:
    if not words:
        return []
    ordered = sorted(words, key=lambda w: (w["cy"], w["x"]))
    lines: List[List[Dict]] = []
    for w in ordered:
        placed = False
        for line in reversed(lines[-6:]):
            avg_cy = sum(t["cy"] for t in line) / len(line)
            tol = max(12.0, min(t["h"] for t in line) * 0.65, w["h"] * 0.65)
            if abs(w["cy"] - avg_cy) <= tol:
                line.append(w)
                placed = True
                break
        if not placed:
            lines.append([w])
    lines.sort(key=lambda ln: sum(t["cy"] for t in ln) / len(ln))
    for ln in lines:
        ln.sort(key=lambda t: t["x"])
    return lines


def _detect_vtu_columns(lines: List[List[Dict]], img_w: int) -> Optional[Dict]:
    """Locate the VTU marks table header row and compute X column boundaries."""
    # Flatten candidate header words in case header labels wrap slightly in Y
    all_words = [w for ln in lines for w in ln]
    int_candidates = [w for w in all_words if w["text"].upper().strip(":.,|") == "INTERNAL"]
    ext_candidates = [w for w in all_words if w["text"].upper().strip(":.,|") == "EXTERNAL"]
    tot_candidates = [w for w in all_words if w["text"].upper().strip(":.,|") == "TOTAL"]

    for int_w in int_candidates:
        ext_w = next((w for w in ext_candidates if abs(w["cy"] - int_w["cy"]) <= 35 and w["x"] > int_w["x"]), None)
        tot_w = next((w for w in tot_candidates if abs(w["cy"] - int_w["cy"]) <= 35 and ext_w and w["x"] > ext_w["x"]), None)
        if not ext_w or not tot_w:
            continue

        row_band_words = [w for w in all_words if abs(w["cy"] - int_w["cy"]) <= 35]
        res_w = next((w for w in row_band_words if w["text"].upper().strip(":.,|") == "RESULT" and w["x"] > tot_w["x"]), None)
        ann_w = next((w for w in row_band_words if w["text"].upper().strip(":.,|") == "ANNOUNCED" and w["x"] > tot_w["x"]), None)

        subj_hdrs = sorted(
            [w for w in row_band_words if w["text"].upper().strip(":.,|") == "SUBJECT" and w["x"] < int_w["x"]],
            key=lambda w: w["x"],
        )
        code_x = subj_hdrs[0]["x"] if subj_hdrs else 0
        # Anchor between code and name columns conservatively right after first 'SUBJECT' word
        code_right = int(subj_hdrs[0]["x2"] + (int_w["x"] - code_x) * 0.12) if subj_hdrs else int(int_w["x"] * 0.24)
        name_hdr = next((w for w in row_band_words if w["text"].upper().strip(":.,|") == "NAME" and w["x"] < int_w["x"]), None)
        if name_hdr:
            code_right = min(code_right, int(name_hdr["x"] - 10))
        code_right = max(code_x + 120, min(code_right, int(int_w["x"] * 0.34)))

        int_cx, ext_cx, tot_cx = int_w["cx"], ext_w["cx"], tot_w["cx"]
        if res_w:
            res_cx = res_w["cx"]
        elif ann_w:
            res_cx = (tot_cx + ann_w["cx"]) / 2.0
        else:
            res_cx = tot_cx + (tot_cx - ext_cx)

        col_gap = max(60.0, (ext_cx - int_cx + tot_cx - ext_cx) / 2.0)
        int_left = max(code_right + 120, int(int_cx - col_gap * 0.5))
        int_right = int((int_cx + ext_cx) / 2.0)
        ext_right = int((ext_cx + tot_cx) / 2.0)
        tot_right = int((tot_cx + res_cx) / 2.0)
        res_right = int(ann_w["x"] - 10) if ann_w else img_w

        header_bottom = max(w["y2"] for w in row_band_words)
        return {
            "header_y": header_bottom,
            "code": (max(0, code_x - 40), code_right),
            "name": (code_right, int_left),
            "internal": (int_left, int_right),
            "external": (int_right, ext_right),
            "total": (ext_right, tot_right),
            "result": (tot_right, res_right),
            "row_height_hint": max(30.0, max(w["h"] for w in row_band_words) * 1.4),
        }
    return None


def _is_valid_subject_code(code: str) -> bool:
    code = (code or "").upper().strip()
    if code in HEADER_SKIP_WORDS:
        return False
    if not SUBJECT_CODE_PATTERN.match(code):
        return False
    letters = sum(c.isalpha() for c in code)
    digits = sum(c.isdigit() for c in code)
    return letters >= 2 and digits >= 2


def _extract_subjects_from_vtu_image(gray_img: Image.Image) -> Tuple[List[Dict], str]:
    """
    Table-aware VTU extraction using PSM 11 bounding boxes + targeted cell-crop digits-only OCR.
    Returns (subjects, raw_text).
    """
    words = _get_psm11_words(gray_img)
    lines = _reconstruct_lines_from_words(words)
    raw_text = "\n".join("  ".join(w["text"] for w in ln) for ln in lines)

    cols = _detect_vtu_columns(lines, gray_img.size[0])
    if not cols:
        return [], raw_text

    # Find footer Y cutoff (stop collecting rows once Nomenclature / Note / URL starts)
    footer_y = gray_img.size[1]
    for ln in lines:
        ln_y = sum(w["cy"] for w in ln) / len(ln)
        if ln_y <= cols["header_y"] + 20:
            continue
        joined = " ".join(w["text"] for w in ln)
        if TABLE_STOP_PATTERNS.search(joined) or re.search(r"\b(?:nomenclature|abbreviations|note\s*:)\b", joined, re.IGNORECASE):
            footer_y = min(footer_y, min(w["y"] for w in ln) - 6)
            break

    # Skip secondary header line words ("Code", "Marks", "Updated", "on") right below main header
    table_start_y = cols["header_y"] + 6
    for ln in lines:
        cy = sum(w["cy"] for w in ln) / len(ln)
        if cols["header_y"] <= cy <= cols["header_y"] + cols["row_height_hint"] * 3.0:
            joined = " ".join(w["text"].upper() for w in ln)
            if any(k in joined for k in ("CODE", "MARKS", "UPDATED", "/ UPDATED")) and not any(
                _is_valid_subject_code(w["text"].upper().strip("._|:")) for w in ln
            ):
                table_start_y = max(table_start_y, max(w["y2"] for w in ln) + 4)

    # Identify row anchor lines inside the code column (match FIRST valid code token per line!)
    code_x1, code_x2 = cols["code"]
    anchors: List[Dict] = []
    for ln in lines:
        cy = sum(w["cy"] for w in ln) / len(ln)
        if cy < table_start_y or cy > footer_y:
            continue
        code_words = [w for w in ln if w["cx"] >= code_x1 and w["cx"] < code_x2]
        if not code_words:
            continue
        first_w = code_words[0]
        raw_tok = first_w["text"].upper().strip("._|:,; ")
        if raw_tok in ("CODE", "SUBJECT", "SL", "NO"):
            continue
        if _is_valid_subject_code(raw_tok):
            anchors.append({
                "code": raw_tok,
                "x2": first_w["x2"],
                "y_top": first_w["y"],
                "cy": first_w["cy"],
                "y_bot": first_w["y2"],
                "complete": True,
            })
        elif SUBJECT_CODE_PREFIX_PATTERN.match(raw_tok) and len(raw_tok.rstrip("_")) >= 5:
            anchors.append({
                "code": raw_tok.rstrip("_"),
                "x2": first_w["x2"],
                "y_top": first_w["y"],
                "cy": first_w["cy"],
                "y_bot": first_w["y2"],
                "complete": False,
            })

    if not anchors:
        return [], raw_text

    # Sort anchors top-to-bottom and define clean non-overlapping vertical row bands
    anchors.sort(key=lambda a: a["cy"])
    dedup_anchors = []
    for a in anchors:
        if dedup_anchors and abs(a["cy"] - dedup_anchors[-1]["cy"]) < 18:
            continue
        dedup_anchors.append(a)
    anchors = dedup_anchors

    row_bands: List[Tuple[int, int]] = []
    for idx, a in enumerate(anchors):
        band_top = max(int(table_start_y - 4), int(a["y_top"] - 14))
        if idx + 1 < len(anchors):
            band_bot = int(anchors[idx + 1]["y_top"] - 6)
        else:
            band_bot = min(int(footer_y), int(a["y_top"] + 165))
        if band_bot <= band_top + 18:
            band_bot = min(int(footer_y), band_top + 110)
        row_bands.append((band_top, band_bot))

    # Build subjects using column X-ranges + targeted cell-crop digits-only OCR recovery
    subjects: List[Dict] = []
    seen_codes = set()

    for idx, a in enumerate(anchors):
        band_top, band_bot = row_bands[idx]
        # Narrow single-line band around the anchor for marks (marks are always on the first line of each row!)
        mark_top = max(band_top, int(a["y_top"] - 12))
        mark_bot = min(band_bot, int(a["y_bot"] + max(18, (a["y_bot"] - a["y_top"]) * 0.75)))

        row_words = [w for w in words if band_top <= w["cy"] <= band_bot]

        # 1. Reconstruct Subject Code if split across wrapped line (e.g., "BMATEC3" + "01")
        code = a["code"]
        code_edge_x = a["x2"]
        if not a["complete"]:
            # Only consider wrapped digits/letters directly UNDER this code anchor (within its X footprint)
            sub_code_words = sorted(
                [w for w in row_words if w["x"] <= a["x2"] + 25 and w["x"] >= code_x1 and w["y"] >= a["y_bot"] - 4],
                key=lambda w: (w["y"], w["x"]),
            )
            if sub_code_words:
                cand = re.sub(r"[^A-Z0-9]", "", (a["code"] + sub_code_words[0]["text"]).upper())
                if _is_valid_subject_code(cand):
                    code = cand
                    code_edge_x = max(code_edge_x, sub_code_words[0]["x2"])
            if not _is_valid_subject_code(code):
                crop_code = _ocr_cell_text(
                    gray_img, (code_x1, band_top, min(code_x2, a["x2"] + 45), band_bot), psm=6,
                    whitelist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
                )
                joined_crop = re.sub(r"[^A-Z0-9]", "", crop_code.upper())
                if _is_valid_subject_code(joined_crop):
                    code = joined_crop

        if not _is_valid_subject_code(code) or code in seen_codes:
            continue

        # 2. Subject Name strictly between right edge of code anchor and Internal column!
        nx1 = max(cols["name"][0] - 8, code_edge_x + 10)
        nx2 = cols["internal"][0]
        # Make sure we don't include the subject code word itself or its wrapped suffix
        name_words = sorted(
            [
                w for w in row_words
                if w["cx"] >= code_edge_x + 8 and w["cx"] < nx2
                and not (w["text"].upper().strip("._|:,") == code)
            ],
            key=lambda w: (round(w["cy"] / 18), w["x"]),
        )
        subj_name = " ".join(w["text"] for w in name_words)
        subj_name = re.sub(r"\s{2,}", " ", subj_name).strip(" -:|,._")
        subj_name = re.sub(r"\bMATHEMATICS-HT\b", "MATHEMATICS-III", subj_name)
        subj_name = re.sub(r"\bMATHEMATICS-ID\b", "MATHEMATICS-III", subj_name)
        subj_name = re.sub(r"\bMATHEMATICS-Il\b", "MATHEMATICS-II", subj_name)
        # If name came out completely blank (e.g. faint shaded cell), crop & OCR the name cell!
        if len(subj_name) < 3:
            subj_name_crop = _ocr_cell_text(gray_img, (nx1 - 8, band_top, nx2, band_bot), psm=6)
            subj_name = re.sub(r"\s+", " ", subj_name_crop).strip(" -:|,._")

        # 3. Extract numeric marks strictly from their column X-bands
        def _col_mark(col_key: str) -> Optional[float]:
            cx1, cx2 = cols[col_key]
            cwords = [w for w in row_words if cx1 <= w["cx"] < cx2 and mark_top - 8 <= w["cy"] <= mark_bot + 8]
            for cw in cwords:
                val = _parse_int_mark_token(cw["text"])
                if val is not None:
                    return val
            return None

        i_val = _col_mark("internal")
        e_val = _col_mark("external")
        t_val = _col_mark("total")

        cie_hint = is_cie_only_subject(code, subj_name, i_val or 0.0, e_val or 0.0)

        # 4. Targeted Cell-Crop Digits-Only OCR Fallback for missing or inconsistent numeric cells!
        def _needs_retry() -> bool:
            if t_val is None:
                return True
            if cie_hint:
                return i_val is None
            if i_val is None or e_val is None:
                return True
            return abs((i_val + e_val) - t_val) > 0.01

        if _needs_retry():
            # Slightly taller crop for digits fallback in case of slight skew
            if i_val is None or (not cie_hint and e_val is not None and t_val is not None and abs((i_val + e_val) - t_val) > 0.01):
                c_i = _ocr_cell_number(gray_img, (cols["internal"][0], mark_top, cols["internal"][1], mark_bot))
                if c_i is not None:
                    i_val = c_i
            if not cie_hint and (e_val is None or (i_val is not None and t_val is not None and abs((i_val + e_val) - t_val) > 0.01)):
                c_e = _ocr_cell_number(gray_img, (cols["external"][0], mark_top, cols["external"][1], mark_bot))
                if c_e is not None:
                    e_val = c_e
            if t_val is None or (not cie_hint and i_val is not None and e_val is not None and abs((i_val + e_val) - t_val) > 0.01):
                c_t = _ocr_cell_number(gray_img, (cols["total"][0], mark_top, cols["total"][1], mark_bot))
                if c_t is not None:
                    t_val = c_t

        # 5. Skip if no mark could be extracted at all
        if i_val is None and e_val is None and t_val is None:
            continue

        # 6. Mathematical reconciliation (CIE + SEE = Total)
        cie_only = is_cie_only_subject(code, subj_name, i_val or (t_val or 0.0), e_val or 0.0)
        needs_review = False
        if cie_only:
            if i_val is None and t_val is not None:
                i_val = t_val
            if t_val is None and i_val is not None:
                t_val = i_val
            e_val = 0.0
            if i_val is None or t_val is None or abs(i_val - t_val) > 0.01:
                needs_review = True
        else:
            if i_val is not None and e_val is not None and t_val is not None:
                if abs((i_val + e_val) - t_val) > 0.01:
                    # Trust the mathematically consistent sum and flag for student review
                    t_val = round(i_val + e_val, 2)
                    needs_review = True
            elif i_val is not None and e_val is not None and t_val is None:
                t_val = round(i_val + e_val, 2)
            elif i_val is not None and t_val is not None and e_val is None and t_val >= i_val:
                e_val = round(t_val - i_val, 2)
            elif e_val is not None and t_val is not None and i_val is None and t_val >= e_val:
                i_val = round(t_val - e_val, 2)
            else:
                i_val = i_val or 0.0
                e_val = e_val or 0.0
                t_val = t_val if t_val is not None else round(i_val + e_val, 2)
                needs_review = True

        # Sanity cap
        if t_val > FIXED_MAX_MARKS:
            needs_review = True

        pct = round((t_val / FIXED_MAX_MARKS) * 100.0, 2)
        i_max = 100 if cie_only else 50
        e_max = 0 if cie_only else 50
        pf = evaluate_vtu_pass_fail(code, subj_name, i_val, e_val, t_val, i_max, e_max, FIXED_MAX_MARKS)

        seen_codes.add(code)
        subjects.append({
            "subject_code": code,
            "subject_name": subj_name or code,
            "internal_marks": _clean_num(i_val),
            "internal_max": i_max,
            "external_marks": _clean_num(e_val),
            "external_max": e_max,
            "total_marks": _clean_num(t_val),
            "max_marks": int(FIXED_MAX_MARKS),
            "percentage": pct,
            "is_cie_only": pf["is_cie_only"],
            "result_status": pf["status"],
            "needs_review": needs_review,
        })

    return subjects, raw_text


# ---------------------------------------------------------------------------
# Metadata Helpers (used for semester hint; Name/USN/Dept stay locked!)
# ---------------------------------------------------------------------------

def _normalize_usn_candidate(raw: str) -> Optional[str]:
    cleaned = re.sub(r"[^A-Z0-9]", "", raw.upper())
    if len(cleaned) < 9 or len(cleaned) > 12:
        return None
    match = USN_PATTERN.search(cleaned)
    if match:
        return match.group(1)
    chars = list(cleaned)
    if len(chars) >= 10:
        if chars[0] in ("O", "I"):
            chars[0] = "4" if chars[0] == "O" else "1"
        for i in (3, 4):
            if chars[i] == "O":
                chars[i] = "0"
            elif chars[i] in ("I", "L"):
                chars[i] = "1"
        for i in range(len(chars) - 3, len(chars)):
            if chars[i] == "O":
                chars[i] = "0"
            elif chars[i] in ("I", "L"):
                chars[i] = "1"
    match = USN_PATTERN.search("".join(chars))
    return match.group(1) if match else None


def _extract_usn(text: str) -> str:
    m = USN_LABELED_PATTERN.search(text)
    if m:
        candidate = _normalize_usn_candidate(m.group(1))
        if candidate:
            return candidate
    for token in re.findall(r"[A-Za-z0-9]{10,12}", text):
        candidate = _normalize_usn_candidate(token)
        if candidate:
            return candidate
    return ""


def _extract_semester(text: str) -> Optional[int]:
    m = re.search(
        r"(?:Semester|Sem\.?)\s*[:;\-=]?\s*([1-8]|1st|2nd|3rd|4th|5th|6th|7th|8th|First|Second|Third|Fourth|Fifth|Sixth|Seventh|Eighth|I{1,3}|IV|V|VI{1,3})\b",
        text,
        re.IGNORECASE,
    )
    if m:
        tok = m.group(1).upper()
        if tok.isdigit():
            return int(tok)
        if tok in ORDINAL_SEM_MAP:
            return ORDINAL_SEM_MAP[tok]

    m2 = re.search(
        r"\b([1-8]|1st|2nd|3rd|4th|5th|6th|7th|8th|First|Second|Third|Fourth|Fifth|Sixth|Seventh|Eighth)\s+Semester\b",
        text,
        re.IGNORECASE,
    )
    if m2:
        tok = m2.group(1).upper()
        if tok.isdigit():
            return int(tok)
        return ORDINAL_SEM_MAP.get(tok)
    return None


def _extract_branch(text: str, usn: str) -> str:
    m = re.search(
        r"(?:Branch|Department|Programme|Program)\s*[:;\-=]?\s*([A-Za-z&\s]{2,50})",
        text,
        re.IGNORECASE,
    )
    if m:
        raw_branch = m.group(1).split("\n")[0].strip().upper()
        for alias, code in sorted(BRANCH_ALIASES.items(), key=lambda x: -len(x[0])):
            if alias in raw_branch:
                return code

    if usn:
        usn_match = re.match(r"^[1-4][A-Z]{2}\d{2}([A-Z]{2,3})\d{2,3}$", usn)
        if usn_match:
            bcode = usn_match.group(1)
            if bcode in BRANCH_MAP:
                return bcode
            if bcode in BRANCH_ALIASES:
                return BRANCH_ALIASES[bcode]
    return ""


# ---------------------------------------------------------------------------
# Fallback Line-Based Parser (for digital PDFs & non-VTU-grid layouts)
# ---------------------------------------------------------------------------

def _count_subject_hits(text: str) -> int:
    return sum(1 for line in text.splitlines() if SUBJECT_LINE_START.match(line.strip()))


def _parse_numeric_tokens(tail: str) -> Tuple[str, Optional[float], Optional[float], Optional[float]]:
    cleaned = re.sub(r"\b\d{2,4}[-/]\d{2}[-/]\d{2,4}\b", "", tail).strip()
    cleaned = re.sub(r"(?<=\d)\s*/\s*(?=\d)", " ", cleaned)
    cleaned = re.sub(r"[|=~#*]+", " ", cleaned)
    cleaned = re.sub(r"\b(?:PASS|FAIL|ABSENT|NE|PP|NP|AB)\s*$", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\s+[oO]?[PFAWX]\s*$", "", cleaned, flags=re.IGNORECASE).strip()

    tokens = cleaned.split()
    nums: List[Tuple[int, float]] = []
    idx = len(tokens) - 1
    while idx >= 0 and len(nums) < 3:
        tok = tokens[idx].strip(".,;:-_[](){}")
        if re.match(r"^\d{4}$", tok) and len(nums) == 0:
            a, b = float(tok[:2]), float(tok[2:])
            if a <= 100 and b <= 100:
                nums.append((idx, b))
                nums.append((idx, a))
                idx -= 1
                continue
        val = _parse_int_mark_token(tok)
        if val is not None:
            nums.append((idx, val))
            idx -= 1
            continue
        elif tok.upper() in {"P", "F", "A", "W", "NE", "OP", "PASS", "FAIL", "-", ""}:
            idx -= 1
            continue
        else:
            break

    nums.reverse()
    if len(nums) >= 3:
        subj_name = " ".join(tokens[: nums[0][0]]).strip(" -:|,._")
        return subj_name, nums[-3][1], nums[-2][1], nums[-1][1]
    elif len(nums) == 2:
        subj_name = " ".join(tokens[: nums[0][0]]).strip(" -:|,._")
        a, b = nums[0][1], nums[1][1]
        if a == b and a > 50:
            return subj_name, a, 0.0, b
        if a + b > FIXED_MAX_MARKS and b >= a:
            return subj_name, round(b - a, 2), a, b
        return subj_name, a, b, round(a + b, 2)
    elif len(nums) == 1:
        subj_name = " ".join(tokens[: nums[0][0]]).strip(" -:|,._")
        return subj_name, None, None, nums[0][1]
    return cleaned, None, None, None


def _clean_continuation_line(line: str) -> str:
    txt = re.sub(r"[|=~#*]+", " ", line)
    return re.sub(r"\s{2,}", " ", txt).strip(" -:|,._")


def parse_marksheet_text(text: str, fallback_student: Optional[Dict] = None) -> Dict:
    """Parse OCR / PDF text into structured subject-wise marks."""
    usn = (fallback_student or {}).get("usn", "") or _extract_usn(text)
    student_name = (fallback_student or {}).get("name", "")
    semester = _extract_semester(text) or (fallback_student or {}).get("semester")
    branch = (fallback_student or {}).get("branch", "") or _extract_branch(text, usn)

    subjects: List[Dict] = []
    seen_codes = set()
    raw_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    lines: List[str] = []
    li = 0
    while li < len(raw_lines):
        cur_ln = raw_lines[li]
        sm = SPLIT_SUBJECT_CODE_LINE.match(cur_ln)
        if sm and li + 1 < len(raw_lines):
            nm = SPLIT_CODE_NEXT_DIGITS.match(raw_lines[li + 1])
            if nm:
                merged_code = sm.group(1) + nm.group(1)
                if _is_valid_subject_code(merged_code):
                    lines.append(f"{merged_code} {sm.group(2)}")
                    lines.append(nm.group(2))
                    li += 2
                    continue
        lines.append(cur_ln)
        li += 1

    current_subject: Optional[Dict] = None
    in_footer = False

    for line in lines:
        if subjects and TABLE_STOP_PATTERNS.search(line):
            in_footer = True
            current_subject = None
            continue
        if in_footer:
            continue

        clean_line = line.strip("| ").replace("\t", " ")
        m = SUBJECT_LINE_START.match(clean_line)
        if m:
            code = m.group(1).upper().strip()
            if not _is_valid_subject_code(code) or code in seen_codes or (usn and code == usn):
                continue

            subj_name, internal, external, total = _parse_numeric_tokens(m.group(2).strip())
            subj_name = re.sub(r"\s{2,}", " ", subj_name).strip(" -:|,._")
            if not subj_name or subj_name.upper() in HEADER_SKIP_WORDS:
                continue
            if internal is None and external is None and total is None:
                continue

            i_val = 0.0 if internal is None else internal
            e_val = 0.0 if external is None else external
            if internal is not None and external is not None:
                t_val = round(i_val + e_val, 2)
            elif total is not None and is_cie_only_subject(code, subj_name, total, 0.0):
                i_val, e_val, t_val = total, 0.0, total
            else:
                t_val = total or 0.0
            pct = round((t_val / FIXED_MAX_MARKS) * 100.0, 2)
            cie_only = is_cie_only_subject(code, subj_name, i_val, e_val)
            i_max = 100 if cie_only else 50
            e_max = 0 if cie_only else 50
            pf = evaluate_vtu_pass_fail(code, subj_name, i_val, e_val, t_val, i_max, e_max, FIXED_MAX_MARKS)

            seen_codes.add(code)
            current_subject = {
                "subject_code": code,
                "subject_name": subj_name,
                "internal_marks": _clean_num(i_val),
                "internal_max": i_max,
                "external_marks": _clean_num(e_val),
                "external_max": e_max,
                "total_marks": _clean_num(t_val),
                "max_marks": int(FIXED_MAX_MARKS),
                "percentage": pct,
                "is_cie_only": pf["is_cie_only"],
                "result_status": pf["status"],
                "needs_review": False,
            }
            subjects.append(current_subject)
            continue

        if current_subject is not None:
            if NOISE_LINE_PATTERN.match(line) or PAGE_NOISE_PATTERNS.search(line):
                continue
            cont = _clean_continuation_line(line)
            if not cont:
                continue
            letters = [ch for ch in cont if ch.isalpha()]
            alpha_count = len(letters)
            digit_count = sum(ch.isdigit() for ch in cont)
            if alpha_count >= 2 and digit_count <= 2 and len(cont) <= 60:
                subj_letters = [ch for ch in current_subject["subject_name"] if ch.isalpha()]
                if subj_letters and (sum(c.isupper() for c in subj_letters) / len(subj_letters)) >= 0.85:
                    if (sum(c.isupper() for c in letters) / alpha_count) < 0.70:
                        continue
                cont_clean = re.sub(r"\(1OT\)", "(IOT)", cont)
                if len(current_subject["subject_name"]) + 1 + len(cont_clean) <= 160:
                    current_subject["subject_name"] = f"{current_subject['subject_name']} {cont_clean}".strip()

    total_subjects = len(subjects)
    grand_total = round(sum(float(s["total_marks"]) for s in subjects), 2)
    grand_max = round(total_subjects * FIXED_MAX_MARKS, 2)
    overall_pct = round((grand_total / grand_max) * 100.0, 2) if grand_max > 0 else 0.0

    return {
        "usn": usn,
        "student_name": student_name,
        "semester": semester,
        "branch": branch,
        "subjects": subjects,
        "total_subjects": total_subjects,
        "grand_total_marks": grand_total,
        "grand_max_marks": grand_max,
        "overall_percentage": overall_pct,
    }


def extract_raw_text_from_file(file_path: str) -> Tuple[str, str]:
    """Extract raw text (kept for callers/debugging)."""
    path = Path(file_path)
    ext = path.suffix.lower().lstrip(".")
    if not path.exists():
        raise FileNotFoundError(f"Uploaded marksheet not found: {path.name}")

    if ext == "pdf":
        doc = fitz.open(str(path))
        try:
            max_pages = min(len(doc), 5)
            embedded = "\n".join((doc[i].get_text("text") or "").strip() for i in range(max_pages)).strip()
            if embedded and _count_subject_hits(embedded) >= 1:
                return embedded, "PyMuPDF (digital PDF text layer)"
            pages_txt = []
            for i in range(max_pages):
                pix = doc[i].get_pixmap(dpi=300, colorspace=fitz.csGRAY)
                img = Image.open(io.BytesIO(pix.tobytes("png")))
                pages_txt.append(_ocr_pil_image(img, psm=6).strip())
            return "\n".join(pages_txt).strip(), "PyMuPDF + Tesseract OCR"
        finally:
            doc.close()

    with Image.open(str(path)) as img:
        return _ocr_pil_image(img, psm=6).strip(), "Pillow + Tesseract OCR"


def _finalize_result(
    subjects: List[Dict],
    raw_text: str,
    engine_note: str,
    fallback_student: Optional[Dict] = None,
) -> Dict:
    # Always preserve the registered student's Name, USN, and Department (NO name change from OCR)
    usn = (fallback_student or {}).get("usn") or _extract_usn(raw_text)
    student_name = (fallback_student or {}).get("name") or ""
    branch = (fallback_student or {}).get("branch") or _extract_branch(raw_text, usn)
    semester = _extract_semester(raw_text) or (fallback_student or {}).get("semester")

    total_subjects = len(subjects)
    grand_total = round(sum(float(s["total_marks"]) for s in subjects), 2)
    grand_max = round(total_subjects * FIXED_MAX_MARKS, 2)
    overall_pct = round((grand_total / grand_max) * 100.0, 2) if grand_max > 0 else 0.0

    return {
        "usn": usn,
        "student_name": student_name,
        "semester": semester,
        "branch": branch,
        "subjects": subjects,
        "total_subjects": total_subjects,
        "grand_total_marks": grand_total,
        "grand_max_marks": grand_max,
        "overall_percentage": overall_pct,
        "raw_ocr_text": raw_text,
        "ocr_engine": engine_note,
    }


def extract_marksheet_data(file_path: str, fallback_student: Optional[Dict] = None) -> Dict:
    """
    Maximum-accuracy end-to-end marksheet extraction pipeline:
    1. Digital PDFs with embedded text -> instant PyMuPDF extraction.
    2. Scanned PDFs & images -> 300-DPI grayscale + Tesseract PSM 11 table-cell bounding boxes
       + targeted digits-only cell-crop OCR for any missing/inconsistent mark cell.
    3. Fallback to PSM 6/4 line parser for non-VTU-grid layouts.
    """
    path = Path(file_path)
    ext = path.suffix.lower().lstrip(".")
    if not path.exists():
        raise FileNotFoundError(f"Uploaded marksheet not found: {path.name}")

    if ext == "pdf":
        doc = fitz.open(str(path))
        try:
            max_pages = min(len(doc), 5)
            embedded_pages = [(doc[i].get_text("text") or "").strip() for i in range(max_pages)]
            embedded_combined = "\n".join(p for p in embedded_pages if p).strip()
            if embedded_combined and _count_subject_hits(embedded_combined) >= 1:
                parsed = parse_marksheet_text(embedded_combined, fallback_student=fallback_student)
                parsed["raw_ocr_text"] = embedded_combined
                parsed["ocr_engine"] = "PyMuPDF (Digital PDF)"
                return parsed

            # Scanned PDF: render at 300 DPI grayscale & run table-aware OCR
            all_subjects: List[Dict] = []
            seen_codes = set()
            raw_pages: List[str] = []
            for i in range(max_pages):
                # Skip totally empty pages
                pix = doc[i].get_pixmap(dpi=300, colorspace=fitz.csGRAY)
                img = Image.open(io.BytesIO(pix.tobytes("png")))
                gray = preprocess_image(img)
                page_subs, page_raw = _extract_subjects_from_vtu_image(gray)
                raw_pages.append(page_raw)
                for s in page_subs:
                    if s["subject_code"] not in seen_codes:
                        seen_codes.add(s["subject_code"])
                        all_subjects.append(s)

            combined_raw = "\n".join(p for p in raw_pages if p).strip()
            if all_subjects:
                return _finalize_result(
                    all_subjects,
                    combined_raw,
                    "Tesseract Table-Cell OCR (300 DPI)",
                    fallback_student=fallback_student,
                )

            # Fallback: PSM 6/4 line parser on rendered pages
            fb_pages = []
            for i in range(max_pages):
                pix = doc[i].get_pixmap(dpi=250, colorspace=fitz.csGRAY)
                img = Image.open(io.BytesIO(pix.tobytes("png")))
                txt = _ocr_pil_image(img, psm=6)
                if _count_subject_hits(txt) == 0:
                    alt = _ocr_pil_image(img, psm=4)
                    if _count_subject_hits(alt) > _count_subject_hits(txt):
                        txt = alt
                fb_pages.append(txt.strip())
            fb_raw = "\n".join(p for p in fb_pages if p).strip()
            parsed = parse_marksheet_text(fb_raw, fallback_student=fallback_student)
            parsed["raw_ocr_text"] = fb_raw
            parsed["ocr_engine"] = "PyMuPDF + Tesseract OCR"
            return parsed
        finally:
            doc.close()

    # Image file: JPG / JPEG / PNG
    with Image.open(str(path)) as img:
        gray = preprocess_image(img)
        subs, raw_text = _extract_subjects_from_vtu_image(gray)
        if subs:
            return _finalize_result(
                subs,
                raw_text,
                "Tesseract Table-Cell OCR",
                fallback_student=fallback_student,
            )
        txt = _ocr_pil_image(img, psm=6)
        if _count_subject_hits(txt) == 0:
            alt = _ocr_pil_image(img, psm=4)
            if _count_subject_hits(alt) > _count_subject_hits(txt):
                txt = alt
        parsed = parse_marksheet_text(txt.strip(), fallback_student=fallback_student)
        parsed["raw_ocr_text"] = txt.strip()
        parsed["ocr_engine"] = "Pillow + Tesseract OCR"
        return parsed
