// VirgeBooks printable landscape half-fold booklet view.

const $ = (sel) => document.querySelector(sel);

const PAPER_STYLES = {
  letter: "@page { size: letter landscape; margin: 0; }",
  a4: "@page { size: A4 landscape; margin: 0; }",
};

const STORAGE_KEYS = {
  mode: "virgebooks.printMode",
  paper: "virgebooks.printPaper",
  foldGuide: "virgebooks.printFoldGuide",
  pageNumbers: "virgebooks.printPageNumbers",
  reverseBacks: "virgebooks.printReverseBacks",
  rotateBacks: "virgebooks.printRotateBacks",
};

let currentMode = "booklet"; // "booklet" | "manual" | "sequential"
let manualPass = "fronts";   // "fronts" | "backs"
let pendingPrintPass = null;
let frontsPrinted = false;
let backsPrinted = false;
let currentLayout = null;
let storyId = "";

function readPref(key, fallback) {
  try {
    const val = window.localStorage.getItem(key);
    return val === null ? fallback : val;
  } catch (e) {
    return fallback;
  }
}

function writePref(key, value) {
  try {
    window.localStorage.setItem(key, String(value));
  } catch (e) {
    // Ignore private-browsing storage errors.
  }
}

function getStoryIdFromUrl() {
  const parts = window.location.pathname.replace(/\/+$/, "").split("/");
  return decodeURIComponent(parts[parts.length - 1] || "");
}

function escapeHtml(str) {
  const d = document.createElement("div");
  d.textContent = str || "";
  return d.innerHTML;
}

function applyPaper(paper) {
  const normalized = paper === "a4" ? "a4" : "letter";
  document.body.classList.toggle("paper-a4", normalized === "a4");
  document.body.classList.toggle("paper-letter", normalized !== "a4");
  const styleEl = $("#page-size-style");
  if (styleEl) styleEl.textContent = PAPER_STYLES[normalized];
  writePref(STORAGE_KEYS.paper, normalized);
}

function applyToggles() {
  const foldOn = $("#fold-guide-toggle").checked;
  const numsOn = $("#page-numbers-toggle").checked;
  document.body.classList.toggle("show-fold-guide", foldOn);
  document.body.classList.toggle("show-page-numbers", numsOn);
  writePref(STORAGE_KEYS.foldGuide, foldOn ? "1" : "0");
  writePref(STORAGE_KEYS.pageNumbers, numsOn ? "1" : "0");
}

function getManualOptions() {
  return {
    reverseBacks: $("#reverse-backs-toggle").checked,
    rotateBacks: $("#rotate-backs-toggle").checked,
  };
}

function getVisibleSides(layout) {
  if (currentMode !== "manual") {
    return layout.sides;
  }
  const { reverseBacks } = getManualOptions();
  if (manualPass === "fronts") {
    return layout.sides.filter((s) => s.side === "front");
  }
  const backs = layout.sides.filter((s) => s.side === "back");
  return reverseBacks ? backs.slice().reverse() : backs;
}

function updateManualPanel(layout) {
  const tips = $("#print-tips");
  const panel = $("#manual-panel");
  const printBtn = $("#print-btn");

  if (currentMode !== "manual") {
    panel.classList.add("hidden");
    tips.classList.remove("hidden");
    printBtn.textContent =
      currentMode === "sequential" ? "🖨️ Print pages" : "🖨️ Print booklet";
    renderTips(layout);
    return;
  }

  tips.classList.add("hidden");
  panel.classList.remove("hidden");

  const n = layout.physical_sheets;
  const sheetWord = n === 1 ? "sheet" : "sheets";

  $("#step-fronts-card").classList.toggle("active", manualPass === "fronts");
  $("#step-backs-card").classList.toggle("active", manualPass === "backs");
  $("#fronts-done-pill").classList.toggle("hidden", !frontsPrinted);
  $("#backs-done-pill").classList.toggle("hidden", !backsPrinted);

  $("#print-fronts-btn").textContent = `🖨️ Print fronts (${n} ${sheetWord})`;
  $("#print-backs-btn").textContent = `🖨️ Print backs (${n} ${sheetWord})`;

  printBtn.textContent =
    manualPass === "fronts"
      ? `🖨️ Step 1: Print fronts (${n})`
      : `🖨️ Step 2: Print backs (${n})`;
}

function renderTips(layout) {
  const tips = $("#print-tips");
  if (currentMode === "booklet") {
    const sheetWord = layout.physical_sheets === 1 ? "sheet" : "sheets";
    tips.innerHTML = `
      <span class="tip-pill"><strong>1.</strong> Print in <strong>Landscape</strong></span>
      <span class="tip-pill"><strong>2.</strong> Turn on <strong>Two-sided (Flip on short edge)</strong></span>
      <span class="tip-pill"><strong>3.</strong> Stack all ${layout.physical_sheets} ${sheetWord} in order &amp; <strong>fold in half down the middle!</strong></span>
      <span class="tip-pill"><em>Single-sided printer? Switch Layout to <strong>Booklet (manual two-sided)</strong>.</em></span>
    `;
  } else {
    tips.innerHTML = `
      <span class="tip-pill"><strong>1.</strong> Print in <strong>Landscape</strong> (single-sided)</span>
      <span class="tip-pill"><strong>2.</strong> Keep as two-page spreads, or cut down the middle &amp; staple on the left!</span>
    `;
  }
}

function renderHalfPage(page, sideClass) {
  const el = document.createElement("div");
  el.className = `half-page kind-${page.kind} ${sideClass}`;

  if (page.kind === "cover") {
    const art = page.image_url
      ? `<img src="${escapeHtml(page.image_url)}" alt="" />`
      : `<span class="art-placeholder">📖</span>`;
    const levelHtml = page.level_label
      ? `<span class="cover-level">${escapeHtml(page.level_label)}</span>`
      : "";
    el.innerHTML = `
      <div class="cover-frame">
        <h2 class="cover-title">${escapeHtml(page.title)}</h2>
        <div class="cover-art-wrap">${art}</div>
        <div class="cover-footer">
          <span class="cover-brand">VirgeBooks</span>
          ${levelHtml}
        </div>
      </div>
    `;
    return el;
  }

  if (page.kind === "belongs_to") {
    el.innerHTML = `
      <div class="belongs-box">
        <div class="belongs-icon" aria-hidden="true">📖</div>
        <p class="belongs-heading">This book belongs to</p>
        <div class="belongs-line"></div>
        <p class="belongs-sub">${escapeHtml(page.title)}</p>
      </div>
    `;
    return el;
  }

  if (page.kind === "sketch") {
    el.innerHTML = `
      <p class="sketch-heading">${escapeHtml(page.sentence || "Draw your own picture!")}</p>
      <div class="sketch-frame"></div>
    `;
    return el;
  }

  if (page.kind === "back_cover") {
    const levelHtml = page.level_label
      ? `<div class="back-meta">${escapeHtml(page.level_label)}</div>`
      : "";
    el.innerHTML = `
      <div class="back-colophon">
        <div class="back-logo">📚 VirgeBooks</div>
        <div class="back-title">${escapeHtml(page.title)}</div>
        ${levelHtml}
        <div class="back-meta">Little stories to help you learn to read.</div>
      </div>
    `;
    return el;
  }

  // Story page or The End page
  const art = page.image_url
    ? `<img src="${escapeHtml(page.image_url)}" alt="" />`
    : `<span class="art-placeholder">✨</span>`;
  const pageNumHtml =
    page.page_number !== null && page.page_number !== undefined
      ? `<span class="page-num">${page.page_number}</span>`
      : "";

  el.innerHTML = `
    <div class="page-art-wrap">${art}</div>
    <div class="page-text-wrap">
      <p class="page-sentence">${escapeHtml(page.sentence)}</p>
    </div>
    ${pageNumHtml}
  `;
  return el;
}

function sheetCaptionText(side, mode, passIndex, totalInPass) {
  if (mode === "sequential") {
    return {
      heading: `Sheet ${side.sheet_number}`,
      detail: `${side.left.label}  |  ${side.right.label}`,
    };
  }
  if (mode === "manual") {
    const stepTag = manualPass === "fronts" ? "Step 1 · Front" : "Step 2 · Back";
    const orderNote = totalInPass > 1 ? ` (prints ${passIndex + 1} of ${totalInPass})` : "";
    return {
      heading: `${stepTag} — Sheet ${side.sheet_number}${orderNote}`,
      detail: `Left: ${side.left.label} (p.${side.left.booklet_page})  ·  Right: ${side.right.label} (p.${side.right.booklet_page})`,
    };
  }
  const sideLabel =
    side.sheet_number === 1 && side.side === "front"
      ? "Front (outside cover)"
      : side.side === "front"
      ? "Front"
      : "Back (flip on short edge)";
  return {
    heading: `Sheet ${side.sheet_number} · ${sideLabel}`,
    detail: `Left: ${side.left.label} (p.${side.left.booklet_page})  ·  Right: ${side.right.label} (p.${side.right.booklet_page})`,
  };
}

function renderLayout(layout) {
  currentLayout = layout;
  document.title = `Print: ${layout.title} · VirgeBooks`;
  $("#book-title").textContent = layout.title;

  const sheetWord = layout.physical_sheets === 1 ? "sheet" : "sheets";
  let summaryText = "";
  if (currentMode === "manual") {
    summaryText = `${layout.physical_sheets} ${sheetWord} (manual 2-step) · ${layout.total_pages} booklet pages`;
  } else if (currentMode === "booklet") {
    summaryText = `${layout.physical_sheets} ${sheetWord} (double-sided) · ${layout.total_pages} booklet pages`;
  } else {
    summaryText = `${layout.physical_sheets} ${sheetWord} (single-sided) · ${layout.total_pages} pages`;
  }
  $("#book-summary").textContent = summaryText;

  updateManualPanel(layout);

  const visibleSides = getVisibleSides(layout);
  const { rotateBacks } = getManualOptions();
  const shouldRotate = currentMode === "manual" && manualPass === "backs" && rotateBacks;

  const stage = $("#sheets-stage");
  stage.innerHTML = "";

  visibleSides.forEach((side, idx) => {
    const block = document.createElement("section");
    block.className = "sheet-block";

    const cap = sheetCaptionText(side, currentMode, idx, visibleSides.length);
    const captionEl = document.createElement("div");
    captionEl.className = "sheet-caption no-print";
    captionEl.innerHTML = `<strong>${escapeHtml(cap.heading)}</strong><span>${escapeHtml(cap.detail)}</span>`;
    block.appendChild(captionEl);

    const sheet = document.createElement("div");
    sheet.className = shouldRotate ? "sheet rotated-180" : "sheet";

    const foldLine = document.createElement("div");
    foldLine.className = "fold-line";
    foldLine.setAttribute("aria-hidden", "true");

    sheet.appendChild(renderHalfPage(side.left, "side-left"));
    sheet.appendChild(renderHalfPage(side.right, "side-right"));
    sheet.appendChild(foldLine);

    block.appendChild(sheet);
    stage.appendChild(block);
  });
}

function setManualPass(pass) {
  manualPass = pass === "backs" ? "backs" : "fronts";
  if (currentLayout) {
    renderLayout(currentLayout);
  }
}

function triggerManualPrint(pass) {
  setManualPass(pass);
  pendingPrintPass = manualPass;
  // Let DOM update before opening the browser print dialog.
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      window.print();
    });
  });
}

async function loadLayout(mode) {
  const validModes = ["booklet", "manual", "sequential"];
  currentMode = validModes.includes(mode) ? mode : "booklet";
  writePref(STORAGE_KEYS.mode, currentMode);

  if (currentMode === "manual") {
    manualPass = "fronts";
    frontsPrinted = false;
    backsPrinted = false;
  }

  const apiMode = currentMode === "sequential" ? "sequential" : "booklet";
  const stage = $("#sheets-stage");
  try {
    const res = await fetch(
      `/api/stories/${encodeURIComponent(storyId)}/booklet?mode=${encodeURIComponent(apiMode)}`
    );
    if (!res.ok) {
      throw new Error(res.status === 404 ? "Story not found." : "Could not load booklet.");
    }
    const layout = await res.json();
    renderLayout(layout);
  } catch (err) {
    $("#book-title").textContent = "Couldn't load book";
    $("#book-summary").textContent = "";
    stage.innerHTML = `<p class="error-msg no-print">${escapeHtml(err.message || "Something went wrong.")}</p>`;
  }
}

function init() {
  storyId = getStoryIdFromUrl();

  const savedPaper = readPref(STORAGE_KEYS.paper, "letter");
  $("#paper-select").value = savedPaper === "a4" ? "a4" : "letter";
  applyPaper($("#paper-select").value);

  $("#fold-guide-toggle").checked = readPref(STORAGE_KEYS.foldGuide, "1") !== "0";
  $("#page-numbers-toggle").checked = readPref(STORAGE_KEYS.pageNumbers, "1") !== "0";
  $("#reverse-backs-toggle").checked = readPref(STORAGE_KEYS.reverseBacks, "1") !== "0";
  $("#rotate-backs-toggle").checked = readPref(STORAGE_KEYS.rotateBacks, "0") === "1";
  applyToggles();

  const params = new URLSearchParams(window.location.search);
  const urlMode = params.get("mode");
  const savedMode = readPref(STORAGE_KEYS.mode, "booklet");
  const validModes = ["booklet", "manual", "sequential"];
  const initialMode = validModes.includes(urlMode)
    ? urlMode
    : validModes.includes(savedMode)
    ? savedMode
    : "booklet";
  $("#mode-select").value = initialMode;

  $("#mode-select").addEventListener("change", (e) => loadLayout(e.target.value));
  $("#paper-select").addEventListener("change", (e) => applyPaper(e.target.value));
  $("#fold-guide-toggle").addEventListener("change", applyToggles);
  $("#page-numbers-toggle").addEventListener("change", applyToggles);

  $("#reverse-backs-toggle").addEventListener("change", (e) => {
    writePref(STORAGE_KEYS.reverseBacks, e.target.checked ? "1" : "0");
    if (currentLayout) renderLayout(currentLayout);
  });
  $("#rotate-backs-toggle").addEventListener("change", (e) => {
    writePref(STORAGE_KEYS.rotateBacks, e.target.checked ? "1" : "0");
    if (currentLayout) renderLayout(currentLayout);
  });

  $("#step-fronts-card").addEventListener("click", (e) => {
    if (e.target.closest("button")) return;
    setManualPass("fronts");
  });
  $("#step-backs-card").addEventListener("click", (e) => {
    if (e.target.closest("button")) return;
    setManualPass("backs");
  });
  $("#step-fronts-card").addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      setManualPass("fronts");
    }
  });
  $("#step-backs-card").addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      setManualPass("backs");
    }
  });

  $("#print-fronts-btn").addEventListener("click", () => triggerManualPrint("fronts"));
  $("#print-backs-btn").addEventListener("click", () => triggerManualPrint("backs"));

  $("#print-btn").addEventListener("click", () => {
    if (currentMode === "manual") {
      triggerManualPrint(manualPass);
    } else {
      window.print();
    }
  });

  // After printing Step 1 (fronts), automatically advance preview to Step 2 (backs)!
  window.addEventListener("afterprint", () => {
    if (currentMode !== "manual" || !pendingPrintPass) return;
    if (pendingPrintPass === "fronts") {
      frontsPrinted = true;
      manualPass = "backs";
    } else if (pendingPrintPass === "backs") {
      backsPrinted = true;
    }
    pendingPrintPass = null;
    if (currentLayout) renderLayout(currentLayout);
  });

  $("#back-btn").addEventListener("click", () => {
    if (window.opener && !window.opener.closed) {
      window.close();
      return;
    }
    if (window.history.length > 1) {
      window.history.back();
      return;
    }
    window.location.href = "/";
  });

  loadLayout(initialMode);
}

init();
