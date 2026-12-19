/* Interactive OCR Extraction, Manual Editing, Live Recalculation, Preview & Submit */
(function () {
  const cfg = window.MARKSHEET_CONFIG;
  if (!cfg) return;

  const tbody = document.getElementById("subjects-tbody");
  const addRowBtn = document.getElementById("add-row-btn");
  const extractBtn = document.getElementById("extract-ocr-btn");
  const saveDraftBtn = document.getElementById("save-draft-btn");
  const previewBtn = document.getElementById("preview-submit-btn");
  const confirmSubmitBtn = document.getElementById("confirm-submit-btn");
  const closeModalBtns = document.querySelectorAll("[data-close-modal]");
  const modal = document.getElementById("preview-modal");
  const feedbackBox = document.getElementById("workspace-feedback");
  const rawOcrPre = document.getElementById("raw-ocr-text");
  const ocrEngineSpan = document.getElementById("ocr-engine-note");

  const metaUsn = document.getElementById("meta-usn");
  const metaName = document.getElementById("meta-name");
  const metaSem = document.getElementById("meta-sem");
  const metaBranch = document.getElementById("meta-branch");

  const sumSubjects = document.getElementById("sum-subjects");
  const sumTotal = document.getElementById("sum-total");
  const sumMax = document.getElementById("sum-max");
  const sumPct = document.getElementById("sum-pct");

  function showFeedback(messages, type = "error") {
    if (!feedbackBox) return;
    const list = Array.isArray(messages) ? messages : [messages];
    const cls =
      type === "success"
        ? "alert-success"
        : type === "warning"
        ? "alert-warning"
        : "alert-error";
    const html =
      list.length === 1
        ? `<span>${escapeHtml(list[0])}</span>`
        : `<div><strong>Please review:</strong><ul style="margin:0.35rem 0 0 1.2rem;padding:0;">${list
            .map((m) => `<li>${escapeHtml(m)}</li>`)
            .join("")}</ul></div>`;
    feedbackBox.innerHTML = `<div class="alert ${cls}" style="margin-bottom:1rem;">${html}</div>`;
    feedbackBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function clearFeedback() {
    if (feedbackBox) feedbackBox.innerHTML = "";
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtNum(val) {
    const num = Number(val);
    if (!Number.isFinite(num)) return "0";
    return Number.isInteger(num) ? String(num) : num.toFixed(2);
  }

  function createRowHtml(subj = {}) {
    const code = subj.subject_code ?? "";
    const name = subj.subject_name ?? "";
    const internal = subj.internal_marks ?? "";
    const external = subj.external_marks ?? "";

    return `
      <tr class="subject-row">
        <td><input type="text" class="tbl-input code" data-field="subject_code" value="${escapeHtml(code)}" placeholder="BEC401" maxlength="15"></td>
        <td><input type="text" class="tbl-input name" data-field="subject_name" value="${escapeHtml(name)}" placeholder="Subject Name"></td>
        <td><input type="number" step="0.5" min="0" max="100" class="tbl-input num" data-field="internal_marks" value="${escapeHtml(internal)}" placeholder="0"></td>
        <td><input type="number" step="0.5" min="0" max="100" class="tbl-input num" data-field="external_marks" value="${escapeHtml(external)}" placeholder="0"></td>
        <td class="num-col fw-bold" data-calc="total">0</td>
        <td class="num-col fw-bold" data-calc="pct">0.00%</td>
        <td class="center-col">
          <button type="button" class="btn btn-danger btn-sm remove-row-btn" title="Remove row">Remove</button>
        </td>
      </tr>
    `;
  }

  function collectSubjects() {
    const rows = [];
    if (!tbody) return rows;
    tbody.querySelectorAll("tr.subject-row").forEach((tr) => {
      const get = (field) => tr.querySelector(`[data-field="${field}"]`)?.value ?? "";
      rows.push({
        subject_code: get("subject_code").trim().toUpperCase(),
        subject_name: get("subject_name").trim(),
        internal_marks: get("internal_marks").trim(),
        external_marks: get("external_marks").trim(),
      });
    });
    return rows;
  }

  function recalculate() {
    if (!tbody) return;
    let totalSubjects = 0;
    let grandTotal = 0;
    const MAX_PER_SUBJECT = 100;

    tbody.querySelectorAll("tr.subject-row").forEach((tr) => {
      const iEl = tr.querySelector('[data-field="internal_marks"]');
      const eEl = tr.querySelector('[data-field="external_marks"]');
      const codeEl = tr.querySelector('[data-field="subject_code"]');
      const nameEl = tr.querySelector('[data-field="subject_name"]');

      const iVal = parseFloat(iEl.value);
      const eVal = parseFloat(eEl.value);
      const safeI = Number.isFinite(iVal) ? iVal : 0;
      const safeE = Number.isFinite(eVal) ? eVal : 0;
      const rowTotal = Math.round((safeI + safeE) * 100) / 100;

      const hasContent =
        codeEl.value.trim() ||
        nameEl.value.trim() ||
        iEl.value.trim() !== "" ||
        eEl.value.trim() !== "";

      // Live range highlight (fixed max marks = 100)
      iEl.classList.toggle("invalid", iEl.value.trim() !== "" && (isNaN(iVal) || iVal < 0 || iVal > MAX_PER_SUBJECT || rowTotal > MAX_PER_SUBJECT));
      eEl.classList.toggle("invalid", eEl.value.trim() !== "" && (isNaN(eVal) || eVal < 0 || eVal > MAX_PER_SUBJECT || rowTotal > MAX_PER_SUBJECT));

      const rowPct = (rowTotal / MAX_PER_SUBJECT) * 100;
      tr.querySelector('[data-calc="total"]').textContent = fmtNum(rowTotal);
      tr.querySelector('[data-calc="pct"]').textContent = `${rowPct.toFixed(2)}%`;

      if (hasContent) {
        totalSubjects += 1;
        grandTotal += rowTotal;
      }
    });

    const grandMax = totalSubjects * MAX_PER_SUBJECT;
    const overallPct = grandMax > 0 ? (grandTotal / grandMax) * 100 : 0;
    if (sumSubjects) sumSubjects.textContent = String(totalSubjects);
    if (sumTotal) sumTotal.textContent = fmtNum(Math.round(grandTotal * 100) / 100);
    if (sumMax) sumMax.textContent = fmtNum(grandMax);
    if (sumPct) sumPct.textContent = `${overallPct.toFixed(2)}%`;
  }

  function validateClientSide() {
    const errors = [];
    const usn = (metaUsn?.value || "").trim().toUpperCase();
    const name = (metaName?.value || "").trim();
    const sem = parseInt(metaSem?.value || "0", 10);
    const branch = (metaBranch?.value || "").trim().toUpperCase();

    if (!usn) errors.push("Student USN is required.");
    if (name.length < 2) errors.push("Student Name is required.");
    if (sem < 1 || sem > 8) errors.push("Semester must be between 1 and 8.");
    if (!branch) errors.push("Branch is required.");

    const seen = new Set();
    let validCount = 0;
    const rows = collectSubjects();
    rows.forEach((r, idx) => {
      const hasAny = r.subject_code || r.subject_name || r.internal_marks !== "" || r.external_marks !== "";
      if (!hasAny) return;
      validCount += 1;
      const prefix = r.subject_code ? `Row ${idx + 1} (${r.subject_code})` : `Row ${idx + 1}`;
      if (!r.subject_code) errors.push(`${prefix}: Subject Code is required.`);
      else if (seen.has(r.subject_code)) errors.push(`${prefix}: Duplicate Subject Code.`);
      else seen.add(r.subject_code);

      if (r.subject_name.length < 2) errors.push(`${prefix}: Subject Name is required.`);

      const iVal = parseFloat(r.internal_marks);
      const eVal = parseFloat(r.external_marks);

      if (r.internal_marks === "" || Number.isNaN(iVal)) {
        errors.push(`${prefix}: Internal Marks are required.`);
      } else if (iVal < 0 || iVal > 100) {
        errors.push(`${prefix}: Internal Marks (${iVal}) must be between 0 and 100.`);
      }

      if (r.external_marks === "" || Number.isNaN(eVal)) {
        errors.push(`${prefix}: External Marks are required.`);
      } else if (eVal < 0 || eVal > 100) {
        errors.push(`${prefix}: External Marks (${eVal}) must be between 0 and 100.`);
      }

      if (!Number.isNaN(iVal) && !Number.isNaN(eVal) && iVal + eVal > 100) {
        errors.push(`${prefix}: Total Marks (${fmtNum(iVal + eVal)}) cannot exceed 100.`);
      }
    });

    if (validCount === 0) {
      errors.push("Add or extract at least one subject with valid marks before submitting.");
    }
    return errors;
  }

  function populatePreviewModal() {
    document.getElementById("prev-usn").textContent = (metaUsn.value || "").trim().toUpperCase();
    document.getElementById("prev-name").textContent = (metaName.value || "").trim();
    document.getElementById("prev-sem").textContent = `Semester ${metaSem.value}`;
    document.getElementById("prev-branch").textContent = metaBranch.options[metaBranch.selectedIndex]?.text || metaBranch.value;

    const prevBody = document.getElementById("prev-tbody");
    prevBody.innerHTML = "";
    let count = 0;
    let grandTotal = 0;

    collectSubjects().forEach((r) => {
      if (!r.subject_code && !r.subject_name) return;
      count += 1;
      const iVal = parseFloat(r.internal_marks) || 0;
      const eVal = parseFloat(r.external_marks) || 0;
      const total = Math.round((iVal + eVal) * 100) / 100;
      const pct = total;
      grandTotal += total;

      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td class="center-col">${count}</td>
        <td class="fw-bold">${escapeHtml(r.subject_code)}</td>
        <td>${escapeHtml(r.subject_name)}</td>
        <td class="num-col">${fmtNum(iVal)}</td>
        <td class="num-col">${fmtNum(eVal)}</td>
        <td class="num-col fw-bold">${fmtNum(total)}</td>
        <td class="num-col fw-bold">${pct.toFixed(2)}%</td>
      `;
      prevBody.appendChild(tr);
    });

    const grandMax = count * 100;
    const overall = grandMax > 0 ? (grandTotal / grandMax) * 100 : 0;
    document.getElementById("prev-total-subjects").textContent = String(count);
    document.getElementById("prev-grand-total").textContent = `${fmtNum(grandTotal)} / ${fmtNum(grandMax)}`;
    document.getElementById("prev-overall-pct").textContent = `${overall.toFixed(2)}%`;
  }

  async function saveToServer(action) {
    clearFeedback();
    const payload = {
      action,
      usn: (metaUsn?.value || "").trim().toUpperCase(),
      student_name: (metaName?.value || "").trim(),
      semester: metaSem?.value || "",
      branch: (metaBranch?.value || "").trim().toUpperCase(),
      subjects: collectSubjects(),
    };

    const btn = action === "submit" ? confirmSubmitBtn : saveDraftBtn;
    const oldText = btn ? btn.innerHTML : "";
    if (btn) {
      btn.disabled = true;
      btn.innerHTML = `<span class="spinner"></span> ${action === "submit" ? "Submitting..." : "Saving..."}`;
    }

    try {
      const resp = await fetch(cfg.saveUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": cfg.csrfToken,
        },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        if (modal) modal.classList.remove("open");
        showFeedback(data.errors || ["Could not save marksheet."], "error");
        return;
      }
      if (action === "submit") {
        window.location.reload();
      } else {
        showFeedback(data.message || "Draft saved successfully.", "success");
      }
    } catch (err) {
      showFeedback("Network error while saving. Please try again.", "error");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = oldText;
      }
    }
  }

  if (extractBtn) {
    extractBtn.addEventListener("click", async () => {
      clearFeedback();
      const oldHtml = extractBtn.innerHTML;
      extractBtn.disabled = true;
      extractBtn.innerHTML = `<span class="spinner"></span> Running OCR Extraction...`;

      try {
        const resp = await fetch(cfg.extractUrl, {
          method: "POST",
          headers: { "X-CSRF-Token": cfg.csrfToken },
        });
        const data = await resp.json();
        if (!resp.ok || !data.ok) {
          showFeedback(data.errors || ["OCR extraction failed."], "error");
          return;
        }
        const extracted = data.data;
        if (extracted.usn && metaUsn) metaUsn.value = extracted.usn;
        if (extracted.student_name && metaName) metaName.value = extracted.student_name;
        if (extracted.semester && metaSem) metaSem.value = String(extracted.semester);
        if (extracted.branch && metaBranch) metaBranch.value = extracted.branch;

        if (tbody) {
          if (extracted.subjects && extracted.subjects.length > 0) {
            tbody.innerHTML = extracted.subjects.map(createRowHtml).join("");
          } else {
            tbody.innerHTML = createRowHtml();
          }
          recalculate();
        }
        if (rawOcrPre) rawOcrPre.textContent = extracted.raw_ocr_text || "(No text detected)";
        if (ocrEngineSpan) ocrEngineSpan.textContent = extracted.ocr_engine || "Tesseract OCR";

        const count = (extracted.subjects || []).length;
        if (count > 0) {
          showFeedback(
            `OCR extracted ${count} subject(s). Please verify every detail carefully and correct any OCR mistakes before submitting.`,
            "success"
          );
        } else {
          showFeedback(
            "OCR completed, but no subject rows matched automatically. You can inspect the Raw OCR Text below and add subjects manually.",
            "warning"
          );
        }
      } catch (err) {
        showFeedback("Network or server error during OCR extraction.", "error");
      } finally {
        extractBtn.disabled = false;
        extractBtn.innerHTML = oldHtml;
      }
    });
  }

  if (addRowBtn && tbody) {
    addRowBtn.addEventListener("click", () => {
      const emptyPlaceholder = tbody.querySelector(".empty-row");
      if (emptyPlaceholder) emptyPlaceholder.remove();
      tbody.insertAdjacentHTML("beforeend", createRowHtml());
      recalculate();
    });
  }

  if (tbody) {
    tbody.addEventListener("input", (e) => {
      if (e.target.matches('[data-field="subject_code"]')) {
        e.target.value = e.target.value.toUpperCase();
      }
      recalculate();
    });
    tbody.addEventListener("click", (e) => {
      if (e.target.classList.contains("remove-row-btn")) {
        e.target.closest("tr.subject-row")?.remove();
        recalculate();
      }
    });
    recalculate();
  }

  if (saveDraftBtn) {
    saveDraftBtn.addEventListener("click", () => saveToServer("draft"));
  }

  if (previewBtn) {
    previewBtn.addEventListener("click", () => {
      clearFeedback();
      const errs = validateClientSide();
      if (errs.length > 0) {
        showFeedback(errs, "error");
        return;
      }
      populatePreviewModal();
      modal?.classList.add("open");
    });
  }

  if (confirmSubmitBtn) {
    confirmSubmitBtn.addEventListener("click", () => saveToServer("submit"));
  }

  closeModalBtns.forEach((btn) => {
    btn.addEventListener("click", () => modal?.classList.remove("open"));
  });

  if (modal) {
    modal.addEventListener("click", (e) => {
      if (e.target === modal) modal.classList.remove("open");
    });
  }
})();
