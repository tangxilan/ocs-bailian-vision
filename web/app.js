const state = {
  activeTab: "monitor",
  bankPage: 1,
  bankFilter: "all",
  bankSearch: "",
  bankItems: [],
  bankSelected: new Set(),
  reviewPage: 1,
  reviewSearch: "",
  reviewGroup: "",
  reviewMastery: "all",
  reviewHideAnswer: false,
  reviewMode: "list",
  reviewItems: [],
  reviewSelected: new Set(),
  flashcardIndex: 0,
  flashcardRevealed: false,
  pgImages: [],
  ocsJsonText: "",
  fetchedModels: [],
  modelSnapshot: null,
  rethinkTarget: null,
  subjectCfg: {
    builtin_subjects: [],
    custom_subjects: [],
    auto_save_enabled: false,
    auto_save_all_subjects: false,
    auto_save_subjects: [],
  },
};

const TYPE_NAMES = {
  single: "单选题",
  multiple: "多选题",
  judgement: "判断题",
  completion: "填空题",
  unknown: "未知",
};

function $(id) {
  return document.getElementById(id);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function toast(msg, kind = "info") {
  const container = $("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  container.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

async function apiFetch(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || data.detail || `HTTP ${res.status}`);
  }
  return data;
}

function switchTab(tab) {
  state.activeTab = tab;
  document.querySelectorAll(".nav-btn").forEach((b) => {
    const active = b.dataset.tab === tab;
    b.classList.toggle("active", active);
    if (active) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
  window.scrollTo({ top: 0, behavior: "instant" });
  if (tab === "bank") loadBank();
  if (tab === "review") loadReview();
  if (tab === "ocs") loadOcsConfig();
  if (tab === "bailian") loadConfig();
}

/* ---------- Tabs ---------- */
document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

function openCourseSettings() {
  switchTab("bank");
  $("courseSettingsCard").scrollIntoView({ block: "start" });
  $("revAutoSaveEnabled").focus({ preventScroll: true });
}
$("gotoReviewSubjectsBtn")?.addEventListener("click", openCourseSettings);
$("reviewCourseSettingsBtn")?.addEventListener("click", openCourseSettings);

/* ---------- Appearance ---------- */
function setTheme(theme) {
  const dark = theme === "dark";
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $("themeToggle").setAttribute("aria-label", dark ? "切换到浅色模式" : "切换到深色模式");
  $("themeToggleLabel").textContent = dark ? "切换浅色" : "切换深色";
  try { localStorage.setItem("ocs-ui-theme", dark ? "dark" : "light"); } catch {}
}
let initialTheme = "light";
try { initialTheme = localStorage.getItem("ocs-ui-theme") || "light"; } catch {}
setTheme(initialTheme);
$("themeToggle").addEventListener("click", () => {
  setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
});

function activateOnKey(element, callback) {
  element?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      callback();
    }
  });
}
activateOnKey(document.querySelector(".file-label"), () => $("importBankInput").click());
activateOnKey($("pgDropzone"), () => $("pgFileInput").click());

/* ---------- Lightbox ---------- */
function openLightbox(src) {
  $("lightboxImg").src = src;
  $("lightboxModal").classList.remove("hidden");
}
$("lightboxClose").addEventListener("click", () => $("lightboxModal").classList.add("hidden"));
$("lightboxModal").addEventListener("click", (e) => {
  if (e.target === $("lightboxModal")) $("lightboxModal").classList.add("hidden");
});

/* ---------- Dialog keyboard support ---------- */
const dialogIds = ["questionModal", "rethinkModal", "lightboxModal"];
const dialogTriggers = new Map();
function visibleDialog() {
  return dialogIds.map($).reverse().find((el) => !el.classList.contains("hidden"));
}
function dialogControls(dialog) {
  return [...dialog.querySelectorAll("button:not(:disabled), input:not([type=hidden]):not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex='0']")]
    .filter((el) => el.getClientRects().length > 0);
}
dialogIds.forEach((id) => {
  const dialog = $(id);
  new MutationObserver(() => {
    if (!dialog.classList.contains("hidden")) {
      if (!dialogTriggers.has(id)) dialogTriggers.set(id, document.activeElement);
      if (visibleDialog() === dialog && !dialog.contains(document.activeElement)) {
        dialogControls(dialog)[0]?.focus();
      }
    } else if (dialogTriggers.has(id)) {
      const trigger = dialogTriggers.get(id);
      dialogTriggers.delete(id);
      if (trigger?.isConnected) trigger.focus({ preventScroll: true });
    }
  }).observe(dialog, { attributes: true, attributeFilter: ["class"] });
});
document.addEventListener("keydown", (e) => {
  const dialog = visibleDialog();
  if (!dialog) return;
  if (e.key === "Escape") {
    e.preventDefault();
    dialog.classList.add("hidden");
  } else if (e.key === "Tab") {
    const controls = dialogControls(dialog);
    const first = controls[0], last = controls.at(-1);
    if (!first) return;
    if (e.shiftKey && (document.activeElement === first || !dialog.contains(document.activeElement))) {
      e.preventDefault(); last.focus();
    } else if (!e.shiftKey && (document.activeElement === last || !dialog.contains(document.activeElement))) {
      e.preventDefault(); first.focus();
    }
  }
});

/* ---------- Stats & Monitor ---------- */
function renderStats(stats) {
  $("statTodayQueries").textContent = stats.today_queries ?? 0;
  $("statImageQueries").textContent = stats.image_queries ?? 0;
  $("statCacheRate").textContent = `${stats.cache_hit_rate ?? 0}%`;
  $("statTotalQuestions").textContent = stats.total_questions ?? 0;
  $("statTotalTokens").textContent = (stats.total_tokens ?? 0).toLocaleString();
  if ($("savedCountBadge")) {
    $("savedCountBadge").textContent = String(stats.saved_questions ?? 0);
  }
}

function renderThumbsHtml(thumbs) {
  if (!Array.isArray(thumbs) || thumbs.length === 0) return "";
  return `<div class="q-thumbs">${thumbs
    .map(
      (src, i) => `
      <button type="button" class="thumb-wrap" data-src="${escapeHtml(src)}" aria-label="查看图片${i + 1}">
        <span class="thumb-tag">[图片${i + 1}]</span>
        <img src="${escapeHtml(src)}" alt="图片${i + 1}" loading="lazy" />
      </button>`
    )
    .join("")}</div>`;
}

function buildLogCard(log) {
  const div = document.createElement("div");
  div.className = "q-item";
  const typeLabel = TYPE_NAMES[log.q_type] || log.q_type || "未知";
  const imgBadge = log.has_images ? `<span class="badge badge-vision">含图 ×${log.image_count}</span>` : "";
  const cacheBadge = log.cache_hit ? `<span class="badge badge-cache">缓存命中</span>` : "";
  const statusBadge =
    log.status === "error"
      ? `<span class="badge badge-error">失败</span>`
      : `<span class="badge badge-success">${escapeHtml(log.model || "OK")}</span>`;
  const subjectBadge = log.subject
    ? `<span class="badge badge-subject">${escapeHtml(log.subject)}</span>`
    : "";
  const saveBtnHtml =
    log.status !== "error" && log.answer
      ? `<button type="button" class="btn-star ${log.is_saved ? "saved" : ""}">${log.is_saved ? "★ 已收藏" : "☆ 收藏复习"}</button>`
      : "";
  const rethinkBtnHtml = log.title
    ? `<button type="button" class="btn-rethink" title="换用更强模型或提升推理预算重新思考此题">重新思考</button>`
    : "";

  div.innerHTML = `
    <div class="q-meta">
      <div class="q-meta-left">
        <span class="badge">${escapeHtml(typeLabel)}</span>
        ${subjectBadge}
        ${imgBadge}
        ${cacheBadge}
        ${statusBadge}
      </div>
      <div class="q-meta-right muted">
        ${rethinkBtnHtml}
        ${saveBtnHtml}
        <span>${log.latency_ms ?? 0} ms</span>
        <span>${escapeHtml(log.created_at || "")}</span>
      </div>
    </div>
    <div class="q-title">${escapeHtml(log.title)}</div>
    ${log.options ? `<div class="q-options">${escapeHtml(log.options)}</div>` : ""}
    ${renderThumbsHtml(log.image_thumbnails)}
    ${
      log.status === "error"
        ? `<div class="q-error">错误：${escapeHtml(log.error_msg || "未知错误")}</div>`
        : `<div class="q-answer">答案：${escapeHtml(log.answer)}</div>`
    }
    ${log.analysis ? `<div class="q-analysis">解析：${escapeHtml(log.analysis)}</div>` : ""}
  `;

  div.querySelectorAll(".thumb-wrap").forEach((t) => {
    t.addEventListener("click", () => openLightbox(t.dataset.src));
  });

  const rethinkBtn = div.querySelector(".btn-rethink");
  if (rethinkBtn) {
    rethinkBtn.addEventListener("click", () =>
      openRethinkModal({ kind: "log", logId: log.id, qId: log.question_id, item: log })
    );
  }

  const starBtn = div.querySelector(".btn-star");
  if (starBtn) {
    starBtn.addEventListener("click", async () => {
      try {
        if (log.is_saved && log.question_id) {
          const r = await apiFetch(`/api/questions/${log.question_id}/review`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ is_saved: false }),
          });
          log.is_saved = false;
          if (r.stats) renderStats(r.stats);
          starBtn.classList.remove("saved");
          starBtn.textContent = "☆ 收藏复习";
          toast("已移出复习本", "info");
        } else {
          const r = await apiFetch(`/api/logs/${log.id}/save`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({}),
          });
          log.is_saved = true;
          log.question_id = r.item?.id || log.question_id;
          if (r.stats) renderStats(r.stats);
          starBtn.classList.add("saved");
          starBtn.textContent = "★ 已收藏";
          toast("已收藏到复习本", "ok");
        }
      } catch (err) {
        toast(err.message, "err");
      }
    });
  }
  return div;
}

async function loadLogsAndStats() {
  try {
    const [stats, logsRes] = await Promise.all([apiFetch("/api/stats"), apiFetch("/api/logs?limit=80")]);
    renderStats(stats);
    const list = $("logsList");
    list.innerHTML = "";
    if (!logsRes.items.length) {
      list.innerHTML = `<div class="empty-state">暂无搜题记录。启动 OCS 并配置本软件后，题目与图片会实时出现在这里。</div>`;
      return;
    }
    logsRes.items.forEach((item) => list.appendChild(buildLogCard(item)));
  } catch (err) {
    toast(`加载监控失败: ${err.message}`, "err");
  }
}

$("refreshLogsBtn").addEventListener("click", loadLogsAndStats);
$("clearLogsBtn").addEventListener("click", async () => {
  if (!confirm("确定清空所有实时监控日志？")) return;
  await apiFetch("/api/logs", { method: "DELETE" });
  loadLogsAndStats();
  toast("日志已清空", "ok");
});

function connectSSE() {
  const es = new EventSource("/api/events");
  es.addEventListener("init", (e) => {
    const data = JSON.parse(e.data);
    if (data.stats) renderStats(data.stats);
    $("sseStateLabel").textContent = "实时流已连接";
  });
  es.addEventListener("query_log", (e) => {
    const data = JSON.parse(e.data);
    if (data.stats) renderStats(data.stats);
    if (data.log) {
      const list = $("logsList");
      const empty = list.querySelector(".empty-state");
      if (empty) empty.remove();
      list.prepend(buildLogCard(data.log));
    }
  });
  es.addEventListener("logs_cleared", (e) => {
    const data = JSON.parse(e.data);
    if (data.stats) renderStats(data.stats);
    $("logsList").innerHTML = `<div class="empty-state">暂无搜题记录。</div>`;
  });
  es.onerror = () => {
    $("sseStateLabel").textContent = "实时流重连中...";
  };
}

/* ---------- Health ---------- */
async function refreshHealth() {
  try {
    const h = await apiFetch("/api/health");
    $("statusDot").classList.add("online");
    $("statusText").textContent = `运行中 :${h.port}`;
    if (h.version && $("appVersionBadge")) {
      $("appVersionBadge").textContent = `v${h.version}`;
    }
    $("apiKeyHint").textContent = h.has_api_key ? "百炼 API Key 已配置" : "未配置百炼 Key（请前往设置）";
  } catch {
    $("statusDot").classList.remove("online");
    $("statusText").textContent = "服务离线";
  }
}

/* ---------- Export Helper ---------- */
async function downloadReviewExport(opts) {
  const res = await fetch("/api/review/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(opts),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || err.error || `HTTP ${res.status}`);
  }
  const blob = await res.blob();
  const ext = opts.format === "markdown" ? "md" : opts.format === "json" ? "json" : "html";
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `ocs_review_${new Date().toISOString().slice(0, 10)}.${ext}`;
  a.click();
  URL.revokeObjectURL(a.href);
}

/* ---------- Local Bank ---------- */
function syncBankSelectionUi() {
  const count = state.bankSelected.size;
  $("bankSelectedCount").textContent = String(count);
  $("bankBatchBar").classList.toggle("hidden", count === 0);
  const allCurrentChecked =
    state.bankItems.length > 0 && state.bankItems.every((it) => state.bankSelected.has(it.id));
  if ($("bankSelectAll")) $("bankSelectAll").checked = allCurrentChecked;
  if ($("bankSelectAllTop")) $("bankSelectAllTop").checked = allCurrentChecked;
}

async function loadBank() {
  try {
    const params = new URLSearchParams({
      search: state.bankSearch,
      filter: state.bankFilter,
      page: String(state.bankPage),
      page_size: "15",
    });
    const res = await apiFetch(`/api/questions?${params.toString()}`);
    state.bankItems = res.items || [];
    const list = $("bankList");
    list.innerHTML = "";
    if (!state.bankItems.length) {
      list.innerHTML = `<div class="empty-state">暂无匹配的题目</div>`;
      $("bankPagination").innerHTML = "";
      syncBankSelectionUi();
      return;
    }

    state.bankItems.forEach((item) => {
      const div = document.createElement("div");
      div.className = "q-item";
      const typeLabel = TYPE_NAMES[item.q_type] || item.q_type;
      const checked = state.bankSelected.has(item.id);
      div.innerHTML = `
        <div class="q-meta">
          <div class="q-meta-left">
            <input type="checkbox" class="q-select-box" aria-label="选择题目" ${checked ? "checked" : ""} />
            <span class="badge">${escapeHtml(typeLabel)}</span>
            ${item.subject ? `<span class="badge badge-subject">${escapeHtml(item.subject)}</span>` : ""}
            ${item.has_images ? `<span class="badge badge-vision">含图 ×${item.image_count}</span>` : ""}
            ${item.is_saved ? `<span class="badge badge-group">${escapeHtml(item.review_group || "默认复习本")}</span>` : ""}
            <span class="badge">${escapeHtml(item.model || item.source)}</span>
            <span class="muted">命中 ${item.hit_count ?? 0} 次</span>
          </div>
          <div class="q-meta-right">
            <button type="button" class="btn-star ${item.is_saved ? "saved" : ""}">${item.is_saved ? "★ 已收藏" : "☆ 收藏"}</button>
            <button class="btn btn-secondary btn-sm rethink-btn">重新思考</button>
            <button class="btn btn-secondary btn-sm edit-btn">编辑</button>
            <button class="btn btn-danger-ghost btn-sm del-btn">删除</button>
          </div>
        </div>
        <div class="q-title">${escapeHtml(item.title)}</div>
        ${item.options ? `<div class="q-options">${escapeHtml(item.options)}</div>` : ""}
        ${renderThumbsHtml(item.image_thumbnails)}
        <div class="q-answer">答案：${escapeHtml(item.answer)}</div>
        ${item.analysis ? `<div class="q-analysis">解析：${escapeHtml(item.analysis)}</div>` : ""}
        ${item.review_note ? `<div class="q-note">笔记：${escapeHtml(item.review_note)}</div>` : ""}
      `;
      const cb = div.querySelector(".q-select-box");
      cb.addEventListener("change", () => {
        if (cb.checked) state.bankSelected.add(item.id);
        else state.bankSelected.delete(item.id);
        syncBankSelectionUi();
      });
      div.querySelector(".btn-star").addEventListener("click", async () => {
        const nextSaved = !item.is_saved;
        const r = await apiFetch(`/api/questions/${item.id}/review`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ is_saved: nextSaved }),
        });
        if (r.stats) renderStats(r.stats);
        toast(nextSaved ? "已加入复习本" : "已移出复习本", nextSaved ? "ok" : "info");
        loadBank();
      });
      div.querySelectorAll(".thumb-wrap").forEach((t) =>
        t.addEventListener("click", () => openLightbox(t.dataset.src))
      );
      div.querySelector(".rethink-btn").addEventListener("click", () =>
        openRethinkModal({ kind: "question", qId: item.id, item })
      );
      div.querySelector(".edit-btn").addEventListener("click", () => openQuestionModal(item));
      div.querySelector(".del-btn").addEventListener("click", async () => {
        if (!confirm("删除该题目？")) return;
        await apiFetch(`/api/questions/${item.id}`, { method: "DELETE" });
        state.bankSelected.delete(item.id);
        loadBank();
        loadLogsAndStats();
        toast("已删除", "ok");
      });
      list.appendChild(div);
    });

    syncBankSelectionUi();

    const totalPages = Math.max(1, Math.ceil(res.total / res.page_size));
    $("bankPagination").innerHTML = `
      <button class="btn btn-secondary btn-sm" id="prevPageBtn" ${state.bankPage <= 1 ? "disabled" : ""}>上一页</button>
      <span class="muted">第 ${state.bankPage} / ${totalPages} 页（共 ${res.total} 题）</span>
      <button class="btn btn-secondary btn-sm" id="nextPageBtn" ${state.bankPage >= totalPages ? "disabled" : ""}>下一页</button>
    `;
    $("prevPageBtn").onclick = () => {
      if (state.bankPage > 1) {
        state.bankPage--;
        loadBank();
      }
    };
    $("nextPageBtn").onclick = () => {
      if (state.bankPage < totalPages) {
        state.bankPage++;
        loadBank();
      }
    };
  } catch (err) {
    toast(`加载题库失败: ${err.message}`, "err");
  }
}

function toggleSelectAllBank(checked) {
  state.bankItems.forEach((it) => {
    if (checked) state.bankSelected.add(it.id);
    else state.bankSelected.delete(it.id);
  });
  loadBank();
}
$("bankSelectAll").addEventListener("change", (e) => toggleSelectAllBank(e.target.checked));
$("bankSelectAllTop").addEventListener("change", (e) => toggleSelectAllBank(e.target.checked));

$("batchSaveBtn").addEventListener("click", async () => {
  const ids = Array.from(state.bankSelected);
  if (!ids.length) return;
  const group = $("bankBatchGroupInput").value.trim() || "默认复习本";
  const r = await apiFetch("/api/questions/batch-save", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids, is_saved: true, review_group: group }),
  });
  if (r.stats) renderStats(r.stats);
  state.bankSelected.clear();
  loadBank();
  toast(`已将 ${r.updated} 道题加入「${group}」`, "ok");
});

$("batchUnsaveBtn").addEventListener("click", async () => {
  const ids = Array.from(state.bankSelected);
  if (!ids.length) return;
  const r = await apiFetch("/api/questions/batch-save", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids, is_saved: false }),
  });
  if (r.stats) renderStats(r.stats);
  state.bankSelected.clear();
  loadBank();
  toast(`已将 ${r.updated} 道题移出复习本`, "info");
});

$("batchExportHtmlBtn").addEventListener("click", async () => {
  const ids = Array.from(state.bankSelected);
  if (!ids.length) return;
  await downloadReviewExport({ ids, format: "html", title: "OCS 精选复习讲义" });
  toast("已导出所选题目 HTML 讲义", "ok");
});

$("batchExportMdBtn").addEventListener("click", async () => {
  const ids = Array.from(state.bankSelected);
  if (!ids.length) return;
  await downloadReviewExport({ ids, format: "markdown", title: "OCS 精选复习笔记" });
  toast("已导出所选题目 Markdown", "ok");
});

$("batchDeleteBtn").addEventListener("click", async () => {
  const ids = Array.from(state.bankSelected);
  if (!ids.length || !confirm(`确定删除选中的 ${ids.length} 道题目？`)) return;
  const r = await apiFetch("/api/questions/batch-delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids }),
  });
  if (r.stats) renderStats(r.stats);
  state.bankSelected.clear();
  loadBank();
  toast(`已删除 ${r.removed} 道题目`, "ok");
});

$("bankSearchInput").addEventListener("input", (e) => {
  state.bankSearch = e.target.value;
  state.bankPage = 1;
  loadBank();
});

$("bankFilterGroup").querySelectorAll(".seg-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.bankFilter = btn.dataset.filter;
    state.bankPage = 1;
    $("bankFilterGroup").querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
    loadBank();
  });
});

function openQuestionModal(item = null) {
  $("qModalTitle").textContent = item ? "编辑题目" : "新增题目";
  $("qEditId").value = item ? String(item.id) : "";
  $("qEditType").value = item ? item.q_type : "single";
  $("qEditTitle").value = item ? item.title : "";
  $("qEditOptions").value = item ? item.options : "";
  $("qEditAnswer").value = item ? item.answer : "";
  $("qEditAnalysis").value = item ? item.analysis : "";
  $("qEditSubject").value = item ? (item.subject || "待确认") : "";
  $("qEditGroup").value = item ? (item.review_group || "默认复习本") : "默认复习本";
  $("qEditSaved").checked = item ? !!item.is_saved : state.activeTab === "review";
  $("qEditNote").value = item ? (item.review_note || "") : "";
  $("questionModal").classList.remove("hidden");
}

$("addQuestionBtn").addEventListener("click", () => openQuestionModal(null));
$("qModalClose").addEventListener("click", () => $("questionModal").classList.add("hidden"));
$("qModalCancel").addEventListener("click", () => $("questionModal").classList.add("hidden"));
$("qModalSave").addEventListener("click", async () => {
  const id = $("qEditId").value;
  const payload = {
    q_type: $("qEditType").value,
    title: $("qEditTitle").value.trim(),
    options: $("qEditOptions").value.trim(),
    answer: $("qEditAnswer").value.trim(),
    analysis: $("qEditAnalysis").value.trim(),
    subject: $("qEditSubject").value.trim() || "待确认",
    review_group: $("qEditGroup").value.trim() || "默认复习本",
    is_saved: $("qEditSaved").checked,
    review_note: $("qEditNote").value.trim(),
  };
  if (!payload.title || !payload.answer) {
    toast("题目和答案不能为空", "err");
    return;
  }
  try {
    if (id) {
      await apiFetch(`/api/questions/${id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    } else {
      await apiFetch("/api/questions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    }
    $("questionModal").classList.add("hidden");
    if (state.activeTab === "review") loadReview();
    else loadBank();
    loadLogsAndStats();
    toast("保存成功", "ok");
  } catch (err) {
    toast(err.message, "err");
  }
});

async function loadBankExportSubjects() {
  const select = $("bankExportSubject");
  if (!select) return;
  try {
    const res = await apiFetch("/api/questions/subjects");
    const current = select.value;
    select.innerHTML = '<option value="">全部课程</option>';
    (res.subjects || []).forEach((subject) => {
      const option = document.createElement("option");
      option.value = subject;
      option.textContent = subject;
      select.appendChild(option);
    });
    select.value = current;
    $("bankExportHint").textContent = `共 ${(res.subjects || []).length} 门有题目的课程`;
  } catch (err) {
    $("bankExportHint").textContent = `课程列表加载失败：${err.message}`;
  }
}

$("exportSubjectBankBtn")?.addEventListener("click", async () => {
  const subject = $("bankExportSubject").value;
  const format = $("bankExportFormat").value;
  const btn = $("exportSubjectBankBtn");
  btn.disabled = true;
  try {
    const params = new URLSearchParams({ subject, format });
    const response = await fetch(`/api/questions/export/by-subject?${params.toString()}`);
    if (!response.ok) {
      const err = await response.json().catch(() => ({}));
      throw new Error(err.detail || err.error || `HTTP ${response.status}`);
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `ocs_question_bank_${subject || "全部课程"}_${new Date().toISOString().slice(0, 10)}.${format}`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    const disposition = response.headers.get("Content-Disposition") || "";
    const countMatch = disposition.match(/filename\*=UTF-8''([^;]+)/i);
    $("bankExportHint").textContent = "导出已开始";
    toast(`已开始导出「${subject || "全部课程"}」题库（${format.toUpperCase()}）`, "ok");
  } catch (err) {
    toast(`导出失败：${err.message}`, "err");
  } finally {
    btn.disabled = false;
  }
});

$("exportBankBtn").addEventListener("click", async () => {
  const data = await apiFetch("/api/questions/export");
  const blob = new Blob([JSON.stringify(data.items, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `ocs_bailian_bank_${new Date().toISOString().slice(0, 10)}.json`;
  a.click();
  URL.revokeObjectURL(a.href);
});

$("importBankInput").addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  try {
    const text = await file.text();
    const parsed = JSON.parse(text);
    const res = await apiFetch("/api/questions/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(parsed),
    });
    loadBank();
    loadLogsAndStats();
    toast(`成功导入 ${res.imported} 道题目`, "ok");
  } catch (err) {
    toast(`导入失败: ${err.message}`, "err");
  } finally {
    e.target.value = "";
  }
});

$("clearBankBtn").addEventListener("click", async () => {
  if (!confirm("确认清空全部本地题库？此操作不可恢复！")) return;
  await apiFetch("/api/questions", { method: "DELETE" });
  state.bankSelected.clear();
  state.reviewSelected.clear();
  loadBank();
  loadLogsAndStats();
  toast("题库已清空", "ok");
});

/* ---------- Review Notebook ---------- */
function syncReviewSelectionUi() {
  const count = state.reviewSelected.size;
  $("reviewSelectedCount").textContent = String(count);
  $("reviewBatchBar").classList.toggle("hidden", count === 0 || state.reviewMode !== "list");
  if ($("reviewSelectAll")) {
    $("reviewSelectAll").checked =
      state.reviewItems.length > 0 && state.reviewItems.every((it) => state.reviewSelected.has(it.id));
  }
}

async function refreshReviewGroups() {
  try {
    const res = await apiFetch("/api/review/groups");
    const sel = $("reviewGroupSelect");
    const current = state.reviewGroup;
    sel.innerHTML = `<option value="">全部分组</option>`;
    (res.groups || []).forEach((g) => {
      const opt = document.createElement("option");
      opt.value = g.name;
      opt.textContent = `${g.name} (${g.total}题 · 已掌握${g.mastered})`;
      sel.appendChild(opt);
    });
    sel.value = current;
  } catch {
    // ignore
  }
}

function renderFlashcard() {
  const box = $("flashcardBody");
  const items = state.reviewItems;
  if (!items.length) {
    box.innerHTML = `<div class="empty-state">当前筛选条件下没有复习题。</div>`;
    return;
  }
  if (state.flashcardIndex >= items.length) state.flashcardIndex = items.length - 1;
  if (state.flashcardIndex < 0) state.flashcardIndex = 0;

  const item = items[state.flashcardIndex];
  const typeLabel = TYPE_NAMES[item.q_type] || item.q_type;
  box.innerHTML = `
    <div class="flashcard-header">
      <div class="q-meta-left">
        <span class="badge">第 ${state.flashcardIndex + 1} / ${items.length} 题</span>
        <span class="badge">${escapeHtml(typeLabel)}</span>
        <span class="badge badge-group">${escapeHtml(item.review_group || "默认复习本")}</span>
        ${item.mastered ? `<span class="badge badge-mastered">已掌握</span>` : `<span class="badge badge-cache">待复习</span>`}
      </div>
      <div class="q-meta-right">
        <button class="btn btn-secondary btn-sm" id="fcRethinkBtn">重新思考</button>
        <button class="btn btn-secondary btn-sm" id="fcEditNoteBtn">编辑笔记</button>
      </div>
    </div>
    <div class="flashcard-stage">
      <div class="q-title" style="font-size:16px;">${escapeHtml(item.title)}</div>
      ${item.options ? `<div class="q-options">${escapeHtml(item.options)}</div>` : ""}
      ${renderThumbsHtml(item.image_thumbnails)}
      <div style="margin-top:16px;">
        ${
          state.flashcardRevealed
            ? `<div class="q-answer">答案：${escapeHtml(item.answer)}</div>
               ${item.analysis ? `<div class="q-analysis">解析：${escapeHtml(item.analysis)}</div>` : ""}
               ${item.review_note ? `<div class="q-note">我的笔记：${escapeHtml(item.review_note)}</div>` : ""}`
            : `<button type="button" class="answer-masked" id="fcRevealBtn">点击或按空格键显示答案与解析</button>`
        }
      </div>
    </div>
    <div class="flashcard-footer">
      <button class="btn btn-secondary" id="fcPrevBtn" ${state.flashcardIndex <= 0 ? "disabled" : ""}>← 上一题</button>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button class="btn btn-secondary" id="fcToggleRevealBtn">${state.flashcardRevealed ? "隐藏答案" : "显示答案 (Space)"}</button>
        <button class="btn ${item.mastered ? "btn-secondary" : "btn-primary"}" id="fcMasterBtn">${item.mastered ? "取消已掌握" : "✓ 标为已掌握"}</button>
      </div>
      <button class="btn btn-secondary" id="fcNextBtn" ${state.flashcardIndex >= items.length - 1 ? "disabled" : ""}>下一题 →</button>
    </div>
  `;

  box.querySelectorAll(".thumb-wrap").forEach((t) =>
    t.addEventListener("click", () => openLightbox(t.dataset.src))
  );
  const rev = $("fcRevealBtn");
  if (rev) {
    rev.onclick = () => {
      state.flashcardRevealed = true;
      renderFlashcard();
    };
  }
  $("fcToggleRevealBtn").onclick = () => {
    state.flashcardRevealed = !state.flashcardRevealed;
    renderFlashcard();
  };
  $("fcPrevBtn").onclick = () => {
    if (state.flashcardIndex > 0) {
      state.flashcardIndex--;
      state.flashcardRevealed = false;
      renderFlashcard();
    }
  };
  $("fcNextBtn").onclick = () => {
    if (state.flashcardIndex < items.length - 1) {
      state.flashcardIndex++;
      state.flashcardRevealed = false;
      renderFlashcard();
    }
  };
  $("fcRethinkBtn").onclick = () =>
    openRethinkModal({ kind: "question", qId: item.id, item });
  $("fcEditNoteBtn").onclick = () => openQuestionModal(item);
  $("fcMasterBtn").onclick = async () => {
    const nextMastered = !item.mastered;
    const r = await apiFetch(`/api/questions/${item.id}/review`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mastered: nextMastered }),
    });
    item.mastered = nextMastered;
    if (r.stats) renderStats(r.stats);
    renderFlashcard();
    toast(nextMastered ? "已标为已掌握" : "已恢复为待复习", "ok");
  };
}

async function loadReview() {
  try {
    await Promise.all([refreshReviewGroups(), loadSubjectConfig()]);
    const isFlash = state.reviewMode === "flashcard";
    $("reviewListCard").classList.toggle("hidden", isFlash);
    $("reviewFlashcardCard").classList.toggle("hidden", !isFlash);

    const params = new URLSearchParams({
      search: state.reviewSearch,
      filter: state.reviewMastery,
      review_group: state.reviewGroup,
      saved_only: "true",
      page: isFlash ? "1" : String(state.reviewPage),
      page_size: isFlash ? "200" : "15",
    });
    const res = await apiFetch(`/api/questions?${params.toString()}`);
    state.reviewItems = res.items || [];

    if (isFlash) {
      syncReviewSelectionUi();
      renderFlashcard();
      return;
    }

    const list = $("reviewList");
    list.innerHTML = "";
    if (!state.reviewItems.length) {
      list.innerHTML = `<div class="empty-state">复习本暂无匹配的题目。可在「实时监控」或「本地题库」中点击「☆ 收藏复习」或勾选批量加入。</div>`;
      $("reviewPagination").innerHTML = "";
      syncReviewSelectionUi();
      return;
    }

    state.reviewItems.forEach((item) => {
      const div = document.createElement("div");
      div.className = "q-item";
      const typeLabel = TYPE_NAMES[item.q_type] || item.q_type;
      const checked = state.reviewSelected.has(item.id);
      const ansHtml = state.reviewHideAnswer
        ? `<button type="button" class="answer-masked reveal-one">点击显示答案与解析</button>
           <div class="hidden-answer hidden">
             <div class="q-answer">答案：${escapeHtml(item.answer)}</div>
             ${item.analysis ? `<div class="q-analysis">解析：${escapeHtml(item.analysis)}</div>` : ""}
           </div>`
        : `<div class="q-answer">答案：${escapeHtml(item.answer)}</div>
           ${item.analysis ? `<div class="q-analysis">解析：${escapeHtml(item.analysis)}</div>` : ""}`;

      div.innerHTML = `
        <div class="q-meta">
          <div class="q-meta-left">
            <input type="checkbox" class="q-select-box" aria-label="选择题目" ${checked ? "checked" : ""} />
            <span class="badge">${escapeHtml(typeLabel)}</span>
            <span class="badge badge-group">${escapeHtml(item.review_group || "默认复习本")}</span>
            ${item.has_images ? `<span class="badge badge-vision">含图 ×${item.image_count}</span>` : ""}
            ${item.mastered ? `<span class="badge badge-mastered">已掌握</span>` : `<span class="badge badge-cache">待复习</span>`}
          </div>
          <div class="q-meta-right">
            <button class="btn btn-secondary btn-sm master-btn">${item.mastered ? "取消掌握" : "✓ 已掌握"}</button>
            <button class="btn btn-secondary btn-sm rethink-btn">重新思考</button>
            <button class="btn btn-secondary btn-sm edit-btn">编辑/笔记</button>
            <button class="btn btn-danger-ghost btn-sm unsave-btn">移出</button>
          </div>
        </div>
        <div class="q-title">${escapeHtml(item.title)}</div>
        ${item.options ? `<div class="q-options">${escapeHtml(item.options)}</div>` : ""}
        ${renderThumbsHtml(item.image_thumbnails)}
        ${ansHtml}
        ${item.review_note ? `<div class="q-note">我的笔记：${escapeHtml(item.review_note)}</div>` : ""}
      `;

      const cb = div.querySelector(".q-select-box");
      cb.addEventListener("change", () => {
        if (cb.checked) state.reviewSelected.add(item.id);
        else state.reviewSelected.delete(item.id);
        syncReviewSelectionUi();
      });
      const revealBtn = div.querySelector(".reveal-one");
      if (revealBtn) {
        revealBtn.onclick = () => {
          revealBtn.classList.add("hidden");
          div.querySelector(".hidden-answer")?.classList.remove("hidden");
        };
      }
      div.querySelectorAll(".thumb-wrap").forEach((t) =>
        t.addEventListener("click", () => openLightbox(t.dataset.src))
      );
      div.querySelector(".master-btn").addEventListener("click", async () => {
        const r = await apiFetch(`/api/questions/${item.id}/review`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ mastered: !item.mastered }),
        });
        if (r.stats) renderStats(r.stats);
        loadReview();
      });
      div.querySelector(".rethink-btn").addEventListener("click", () =>
        openRethinkModal({ kind: "question", qId: item.id, item })
      );
      div.querySelector(".edit-btn").addEventListener("click", () => openQuestionModal(item));
      div.querySelector(".unsave-btn").addEventListener("click", async () => {
        const r = await apiFetch(`/api/questions/${item.id}/review`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ is_saved: false }),
        });
        state.reviewSelected.delete(item.id);
        if (r.stats) renderStats(r.stats);
        loadReview();
        toast("已移出复习本", "info");
      });
      list.appendChild(div);
    });

    syncReviewSelectionUi();

    const totalPages = Math.max(1, Math.ceil(res.total / res.page_size));
    $("reviewPagination").innerHTML = `
      <button class="btn btn-secondary btn-sm" id="revPrevBtn" ${state.reviewPage <= 1 ? "disabled" : ""}>上一页</button>
      <span class="muted">第 ${state.reviewPage} / ${totalPages} 页（共 ${res.total} 题）</span>
      <button class="btn btn-secondary btn-sm" id="revNextBtn" ${state.reviewPage >= totalPages ? "disabled" : ""}>下一页</button>
    `;
    $("revPrevBtn").onclick = () => {
      if (state.reviewPage > 1) {
        state.reviewPage--;
        loadReview();
      }
    };
    $("revNextBtn").onclick = () => {
      if (state.reviewPage < totalPages) {
        state.reviewPage++;
        loadReview();
      }
    };
  } catch (err) {
    toast(`加载复习本失败: ${err.message}`, "err");
  }
}

$("reviewSearchInput").addEventListener("input", (e) => {
  state.reviewSearch = e.target.value;
  state.reviewPage = 1;
  state.flashcardIndex = 0;
  loadReview();
});
$("reviewGroupSelect").addEventListener("change", (e) => {
  state.reviewGroup = e.target.value;
  state.reviewPage = 1;
  state.flashcardIndex = 0;
  loadReview();
});
$("reviewMasteryGroup").querySelectorAll(".seg-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.reviewMastery = btn.dataset.filter;
    state.reviewPage = 1;
    state.flashcardIndex = 0;
    $("reviewMasteryGroup").querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
    loadReview();
  });
});
$("reviewHideAnswerToggle").addEventListener("change", (e) => {
  state.reviewHideAnswer = e.target.checked;
  loadReview();
});
$("reviewModeGroup").querySelectorAll(".seg-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.reviewMode = btn.dataset.mode;
    state.flashcardIndex = 0;
    state.flashcardRevealed = false;
    $("reviewModeGroup").querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
    loadReview();
  });
});

$("reviewSelectAll").addEventListener("change", (e) => {
  const checked = e.target.checked;
  state.reviewItems.forEach((it) => {
    if (checked) state.reviewSelected.add(it.id);
    else state.reviewSelected.delete(it.id);
  });
  loadReview();
});
$("reviewBatchExportHtmlBtn").addEventListener("click", async () => {
  const ids = Array.from(state.reviewSelected);
  if (!ids.length) return;
  await downloadReviewExport({ ids, format: "html", title: "OCS 精选复习讲义" });
  toast("已导出所选复习讲义", "ok");
});
$("reviewBatchExportMdBtn").addEventListener("click", async () => {
  const ids = Array.from(state.reviewSelected);
  if (!ids.length) return;
  await downloadReviewExport({ ids, format: "markdown", title: "OCS 精选复习笔记" });
  toast("已导出所选 Markdown", "ok");
});
$("reviewBatchRemoveBtn").addEventListener("click", async () => {
  const ids = Array.from(state.reviewSelected);
  if (!ids.length) return;
  const r = await apiFetch("/api/questions/batch-save", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids, is_saved: false }),
  });
  if (r.stats) renderStats(r.stats);
  state.reviewSelected.clear();
  loadReview();
  toast(`已移出 ${r.updated} 道题`, "info");
});

$("reviewExportHtmlBtn").addEventListener("click", async () => {
  await downloadReviewExport({
    saved_only: true,
    review_group: state.reviewGroup,
    format: "html",
    title: state.reviewGroup ? `OCS 复习讲义 - ${state.reviewGroup}` : "OCS 错题与重点复习讲义",
  });
  toast("已导出 HTML 复习讲义", "ok");
});
$("reviewExportMdBtn").addEventListener("click", async () => {
  await downloadReviewExport({
    saved_only: true,
    review_group: state.reviewGroup,
    format: "markdown",
    title: state.reviewGroup ? `OCS 复习笔记 - ${state.reviewGroup}` : "OCS 复习题库",
  });
  toast("已导出 Markdown", "ok");
});
$("reviewExportJsonBtn").addEventListener("click", async () => {
  await downloadReviewExport({
    saved_only: true,
    review_group: state.reviewGroup,
    format: "json",
  });
  toast("已导出 JSON", "ok");
});

window.addEventListener("keydown", (e) => {
  if (state.activeTab !== "review" || state.reviewMode !== "flashcard") return;
  const tag = (e.target?.tagName || "").toLowerCase();
  if (["input", "textarea", "select", "button"].includes(tag) || e.target?.isContentEditable) return;
  if (["questionModal", "rethinkModal", "lightboxModal"].some((id) => !$(id).classList.contains("hidden"))) return;
  if (e.code === "Space") {
    e.preventDefault();
    state.flashcardRevealed = !state.flashcardRevealed;
    renderFlashcard();
  } else if (e.code === "ArrowRight") {
    if (state.flashcardIndex < state.reviewItems.length - 1) {
      state.flashcardIndex++;
      state.flashcardRevealed = false;
      renderFlashcard();
    }
  } else if (e.code === "ArrowLeft") {
    if (state.flashcardIndex > 0) {
      state.flashcardIndex--;
      state.flashcardRevealed = false;
      renderFlashcard();
    }
  }
});

const SOURCE_LABELS = {
  bailian_api: "百炼实时接口",
  openai_compatible: "百炼兼容接口",
  builtin: "内置基线",
};

function renderPresetChips(containerId, items, targetInputId) {
  const row = $(containerId);
  if (!row) return;
  row.innerHTML = "";
  (items || []).forEach((modelId) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip";
    btn.textContent = modelId;
    btn.onclick = () => {
      $(targetInputId).value = modelId;
    };
    row.appendChild(btn);
  });
}

function renderModelSnapshot(snap) {
  if (!snap) return;
  state.modelSnapshot = snap;
  renderPresetChips("visionPresetsRow", snap.vision_presets, "cfgVisionModel");
  renderPresetChips("textPresetsRow", snap.text_presets, "cfgTextModel");

  const badge = $("modelSyncSourceBadge");
  if (badge) {
    badge.textContent = SOURCE_LABELS[snap.source] || snap.source || "内置基线";
  }

  const strat = $("cfgAutoStrategy")?.value || snap.strategy || "balanced";
  const rec = (snap.recommendations && snap.recommendations[strat]) || snap.recommended || {};
  const timeText = snap.fetched_at ? `上次同步: ${snap.fetched_at}` : "尚未从账号同步（当前使用内置基线）";
  const statusEl = $("modelSyncStatus");
  if (statusEl) {
    statusEl.innerHTML =
      `${escapeHtml(timeText)} · 共 ${snap.count ?? 0} 个模型<br/>` +
      `当前策略推荐 → 视觉: <code>${escapeHtml(rec.vision_model || "")}</code> · 文本: <code>${escapeHtml(rec.text_model || "")}</code>`;
  }
}

async function loadModelStatus() {
  try {
    const snap = await apiFetch("/api/models/status");
    renderModelSnapshot(snap);
  } catch (err) {
    console.warn("loadModelStatus failed:", err);
  }
}

/* ---------- Bailian Config ---------- */
async function loadConfig() {
  try {
    const cfg = await apiFetch("/api/config");
    $("cfgApiKey").value = cfg.bailian_api_key || "";
    $("cfgBaseUrl").value = cfg.bailian_base_url || "";
    $("cfgVisionModel").value = cfg.vision_model || "qwen3.7-plus";
    $("cfgTextModel").value = cfg.text_model || "qwen3.8-flash";
    $("cfgUseVisionAll").checked = !!cfg.use_vision_for_all;
    $("cfgAutoFetchModels").checked = cfg.auto_fetch_models !== false;
    $("cfgAutoSelectLatest").checked = cfg.auto_select_latest_models !== false;
    $("cfgAutoStrategy").value = cfg.auto_model_strategy || "balanced";
    $("cfgWhiteBg").checked = !!cfg.white_bg_for_transparent;
    $("cfgAutoDownload").checked = !!cfg.auto_download_image_urls;
    $("cfgEnableCache").checked = !!cfg.enable_cache;
    $("cfgEnableThinking").checked = cfg.enable_thinking !== false;
    $("cfgThinkingBudget").value = cfg.thinking_budget ?? 2048;
    $("cfgMaxTokens").value = cfg.max_tokens ?? 4096;
    $("cfgMinDim").value = cfg.min_image_dimension ?? 28;
    $("cfgMaxDim").value = cfg.max_image_dimension ?? 2048;
    $("cfgTemp").value = cfg.temperature ?? 0.1;
    $("cfgConcurrency").value = cfg.max_concurrency ?? 3;
    $("cfgTimeout").value = cfg.timeout_seconds ?? 55;
    $("cfgPort").value = cfg.port ?? 8765;
    $("cfgApiToken").value = cfg.api_token || "";
    $("cfgCustomPrompt").value = cfg.custom_system_prompt || "";
    await loadModelStatus();
  } catch (err) {
    toast(`读取配置失败: ${err.message}`, "err");
  }
}

$("toggleKeyBtn").addEventListener("click", () => {
  const input = $("cfgApiKey");
  const isPwd = input.type === "password";
  input.type = isPwd ? "text" : "password";
  $("toggleKeyBtn").textContent = isPwd ? "隐藏" : "显示";
});

document.querySelectorAll("[data-baseurl]").forEach((btn) =>
  btn.addEventListener("click", () => ($("cfgBaseUrl").value = btn.dataset.baseurl))
);

$("cfgAutoStrategy").addEventListener("change", () => {
  if (state.modelSnapshot) {
    renderModelSnapshot(state.modelSnapshot);
    const strat = $("cfgAutoStrategy").value;
    const rec = state.modelSnapshot.recommendations?.[strat];
    if ($("cfgAutoSelectLatest").checked && rec) {
      $("cfgVisionModel").value = rec.vision_model;
      $("cfgTextModel").value = rec.text_model;
      toast(`已按策略预选: 视觉 ${rec.vision_model} / 文本 ${rec.text_model}`, "info");
    }
  }
});

function collectConfigPatch() {
  return {
    bailian_api_key: $("cfgApiKey").value.trim(),
    bailian_base_url: $("cfgBaseUrl").value.trim(),
    vision_model: $("cfgVisionModel").value.trim(),
    text_model: $("cfgTextModel").value.trim(),
    use_vision_for_all: $("cfgUseVisionAll").checked,
    auto_fetch_models: $("cfgAutoFetchModels").checked,
    auto_select_latest_models: $("cfgAutoSelectLatest").checked,
    auto_model_strategy: $("cfgAutoStrategy").value,
    white_bg_for_transparent: $("cfgWhiteBg").checked,
    auto_download_image_urls: $("cfgAutoDownload").checked,
    enable_cache: $("cfgEnableCache").checked,
    enable_thinking: $("cfgEnableThinking").checked,
    thinking_budget: Number($("cfgThinkingBudget").value) || 2048,
    max_tokens: Number($("cfgMaxTokens").value) || 4096,
    min_image_dimension: Number($("cfgMinDim").value) || 28,
    max_image_dimension: Number($("cfgMaxDim").value) || 2048,
    temperature: Number($("cfgTemp").value),
    max_concurrency: Number($("cfgConcurrency").value) || 3,
    timeout_seconds: Number($("cfgTimeout").value) || 55,
    port: Number($("cfgPort").value) || 8765,
    api_token: $("cfgApiToken").value.trim(),
    custom_system_prompt: $("cfgCustomPrompt").value,
  };
}

$("syncLatestModelsBtn").addEventListener("click", async () => {
  const btn = $("syncLatestModelsBtn");
  btn.disabled = true;
  btn.textContent = "同步中...";
  try {
    const res = await apiFetch("/api/models/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        bailian_api_key: $("cfgApiKey").value.trim(),
        bailian_base_url: $("cfgBaseUrl").value.trim(),
        strategy: $("cfgAutoStrategy").value,
        apply: $("cfgAutoSelectLatest").checked,
      }),
    });
    if (res.snapshot) {
      renderModelSnapshot(res.snapshot);
      state.fetchedModels = res.snapshot.models || [];
    }
    if (res.applied && res.config) {
      $("cfgVisionModel").value = res.config.vision_model;
      $("cfgTextModel").value = res.config.text_model;
      toast(
        `已同步 ${res.snapshot?.count ?? 0} 个模型并切换为：视觉 ${res.config.vision_model} / 文本 ${res.config.text_model}`,
        "ok"
      );
    } else {
      toast(`已同步 ${res.snapshot?.count ?? 0} 个最新模型`, "ok");
    }
  } catch (err) {
    toast(`同步失败：${err.message}`, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "立即同步并更新推荐模型";
  }
});

$("saveConfigBtn").addEventListener("click", async () => {
  try {
    const patch = collectConfigPatch();
    const res = await apiFetch("/api/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    $("cfgApiKey").value = res.config.bailian_api_key || "";
    refreshHealth();
    toast("配置已保存", "ok");
  } catch (err) {
    toast(`保存失败: ${err.message}`, "err");
  }
});

$("testBailianBtn").addEventListener("click", async () => {
  const banner = $("testResultBanner");
  banner.className = "banner";
  banner.textContent = "正在测试文本模型与视觉识图模型连通性，请稍候...";
  banner.classList.remove("hidden");

  try {
    const res = await apiFetch("/api/config/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        bailian_api_key: $("cfgApiKey").value.trim(),
        bailian_base_url: $("cfgBaseUrl").value.trim(),
        vision_model: $("cfgVisionModel").value.trim(),
        text_model: $("cfgTextModel").value.trim(),
        test_vision: true,
      }),
    });
    banner.className = "banner ok";
    banner.innerHTML = `
      <strong>连通性测试成功！</strong><br/>
      文本模型 (<code>${escapeHtml(res.text?.model)}</code>): 回复 "${escapeHtml(res.text?.reply)}" (${res.text?.latency_ms} ms)<br/>
      视觉模型 (<code>${escapeHtml(res.vision?.model)}</code>): 测试图数字识别为 "${escapeHtml(res.vision?.reply)}" (${res.vision?.latency_ms} ms)
    `;
  } catch (err) {
    banner.className = "banner err";
    banner.textContent = `测试失败：${err.message}`;
  }
});

function renderFetchedModels() {
  const filterText = ($("fetchedModelsFilter").value || "").trim().toLowerCase();
  const list = $("fetchedModelsList");
  const filtered = state.fetchedModels.filter((m) =>
    m.id.toLowerCase().includes(filterText) ||
    (m.owned_by || "").toLowerCase().includes(filterText)
  );
  $("fetchedModelsCount").textContent = String(filtered.length);
  list.innerHTML = "";
  if (!filtered.length) {
    list.innerHTML = `<div class="empty-state">没有匹配的模型</div>`;
    return;
  }
  filtered.forEach((m) => {
    const row = document.createElement("div");
    row.className = "model-row";
    row.innerHTML = `
      <div class="model-row-info">
        <span class="model-row-id">${escapeHtml(m.id)}</span>
        ${m.vision_hint ? `<span class="badge badge-vision">多模态</span>` : ""}
        <span class="muted">${escapeHtml(m.owned_by || "")}</span>
      </div>
      <div class="model-row-actions">
        <button type="button" class="btn btn-secondary btn-sm set-vision-btn">设为视觉</button>
        <button type="button" class="btn btn-secondary btn-sm set-text-btn">设为文本</button>
      </div>
    `;
    row.querySelector(".set-vision-btn").onclick = () => {
      $("cfgVisionModel").value = m.id;
      toast(`已将视觉模型设为 ${m.id}（请记得点击保存配置）`, "ok");
    };
    row.querySelector(".set-text-btn").onclick = () => {
      $("cfgTextModel").value = m.id;
      toast(`已将文本模型设为 ${m.id}（请记得点击保存配置）`, "ok");
    };
    list.appendChild(row);
  });
}

$("fetchModelsBtn").addEventListener("click", async () => {
  const btn = $("fetchModelsBtn");
  btn.disabled = true;
  btn.textContent = "拉取中...";
  try {
    const res = await apiFetch("/api/config/models", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        bailian_api_key: $("cfgApiKey").value.trim(),
        bailian_base_url: $("cfgBaseUrl").value.trim(),
      }),
    });
    state.fetchedModels = res.models || [];
    $("fetchedModelsFilter").value = "";
    renderFetchedModels();
    $("fetchedModelsPanel").classList.remove("hidden");
    toast(`已拉取 ${state.fetchedModels.length} 个可用模型`, "ok");
  } catch (err) {
    toast(`拉取模型失败：${err.message}`, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "拉取账号可用模型";
  }
});

$("fetchedModelsFilter").addEventListener("input", renderFetchedModels);
$("closeModelsPanelBtn").addEventListener("click", () =>
  $("fetchedModelsPanel").classList.add("hidden")
);

/* ---------- OCS Config ---------- */
async function loadOcsConfig() {
  try {
    const res = await apiFetch("/api/ocs-config");
    state.ocsJsonText = res.json_text;
    $("ocsJsonPre").textContent = res.json_text;
  } catch (err) {
    toast(`加载 OCS 配置失败: ${err.message}`, "err");
  }
}

$("copyOcsBtn").addEventListener("click", async () => {
  if (!state.ocsJsonText) await loadOcsConfig();
  try {
    await navigator.clipboard.writeText(state.ocsJsonText);
    toast("已复制 OCS 题库配置 JSON", "ok");
  } catch {
    const ta = document.createElement("textarea");
    ta.value = state.ocsJsonText;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
    toast("已复制 OCS 题库配置 JSON", "ok");
  }
});

/* ---------- Playground ---------- */
function renderPgThumbs() {
  const wrap = $("pgThumbs");
  wrap.innerHTML = "";
  state.pgImages.forEach((dataUrl, idx) => {
    const n = idx + 1;
    const card = document.createElement("div");
    card.className = "pg-thumb-card";
    card.innerHTML = `
      <span class="badge badge-vision">[图片${n}]</span>
      <img src="${escapeHtml(dataUrl)}" alt="图片${n}" />
      <div class="pg-thumb-actions">
        <button type="button" class="btn btn-secondary btn-sm insert-btn">插入题干</button>
        <button type="button" class="btn btn-danger-ghost btn-sm remove-btn">移除</button>
      </div>
    `;
    card.querySelector(".insert-btn").onclick = () => {
      const ta = $("pgTitle");
      ta.value = `${ta.value}${ta.value && !ta.value.endsWith(" ") ? " " : ""}[图片${n}] `;
    };
    card.querySelector(".remove-btn").onclick = () => {
      state.pgImages.splice(idx, 1);
      renderPgThumbs();
    };
    wrap.appendChild(card);
  });
}

function addFilesToPlayground(files) {
  Array.from(files || []).forEach((file) => {
    if (!file.type.startsWith("image/")) return;
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        state.pgImages.push(reader.result);
        renderPgThumbs();
      }
    };
    reader.readAsDataURL(file);
  });
}

$("pgDropzone").addEventListener("click", () => $("pgFileInput").click());
$("pgFileInput").addEventListener("change", (e) => {
  addFilesToPlayground(e.target.files);
  e.target.value = "";
});
$("pgDropzone").addEventListener("dragover", (e) => {
  e.preventDefault();
  $("pgDropzone").classList.add("dragover");
});
$("pgDropzone").addEventListener("dragleave", () => $("pgDropzone").classList.remove("dragover"));
$("pgDropzone").addEventListener("drop", (e) => {
  e.preventDefault();
  $("pgDropzone").classList.remove("dragover");
  addFilesToPlayground(e.dataTransfer.files);
});

window.addEventListener("paste", (e) => {
  if (state.activeTab !== "playground") return;
  const items = e.clipboardData?.items || [];
  const files = [];
  for (const item of items) {
    if (item.type.startsWith("image/")) {
      const f = item.getAsFile();
      if (f) files.push(f);
    }
  }
  if (files.length) {
    addFilesToPlayground(files);
    toast(`已粘贴 ${files.length} 张图片`, "ok");
  }
});

$("pgSendBtn").addEventListener("click", async () => {
  const title = $("pgTitle").value.trim();
  const options = $("pgOptions").value.trim();
  const qType = $("pgType").value;
  if (!title) {
    toast("请先输入题目内容", "err");
    return;
  }

  $("pgSendBtn").disabled = true;
  $("pgSendBtn").textContent = "请求百炼模型中...";
  try {
    const payload = {
      type: qType,
      title,
      options,
      suggestion_title: state.pgImages.length ? title : "",
      suggestion_options: state.pgImages.length && options.includes("[图片") ? options : "",
      images: state.pgImages,
      skip_cache: $("pgSkipCache").checked,
    };
    const res = await apiFetch("/api/query", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    $("pgResultBox").innerHTML = `
      <div class="q-meta">
        <div class="q-meta-left">
          <span class="badge ${res.code === 1 ? "badge-success" : "badge-error"}">${res.code === 1 ? "成功 code=1" : "失败 code=0"}</span>
          ${res.model ? `<span class="badge">${escapeHtml(res.model)}</span>` : ""}
          ${res.cache_hit ? `<span class="badge badge-cache">缓存命中</span>` : ""}
        </div>
        <span class="muted">${res.latency_ms ?? 0} ms</span>
      </div>
      ${
        res.code === 1
          ? `<div class="q-answer">OCS 将接收答案：${escapeHtml(res.answer)}</div>`
          : `<div class="q-error">${escapeHtml(res.msg || "识别失败")}</div>`
      }
      ${res.analysis ? `<div class="q-analysis">解析：${escapeHtml(res.analysis)}</div>` : ""}
      <h3 style="margin:14px 0 8px;font-size:13px;">原始 JSON 响应</h3>
      <pre class="code-block">${escapeHtml(JSON.stringify(res, null, 2))}</pre>
    `;
  } catch (err) {
    toast(err.message, "err");
  } finally {
    $("pgSendBtn").disabled = false;
    $("pgSendBtn").textContent = "发送测试搜题请求 (/api/query)";
  }
});

/* ---------- Subject Auto-Save ---------- */
function updateMonitorAutoSaveBadge() {
  const badge = $("monitorAutoSaveHint");
  if (!badge) return;
  const s = state.subjectCfg;
  if (!s.auto_save_enabled) {
    badge.className = "badge";
    badge.textContent = "按课程自动收藏：未开启";
    return;
  }
  badge.className = "badge badge-success";
  if (s.auto_save_all_subjects) {
    badge.textContent = "自动收藏：全部课程（自动分组）";
    return;
  }
  const picks = s.auto_save_subjects || [];
  badge.textContent = picks.length
    ? `自动收藏：${picks.slice(0, 3).join("、")}${picks.length > 3 ? ` 等${picks.length}门` : ""}`
    : "自动收藏：已开启（未勾选课程）";
}

function renderSubjectGrid() {
  const s = state.subjectCfg;
  $("revAutoSaveEnabled").checked = !!s.auto_save_enabled;
  $("revAutoSaveAll").checked = !!s.auto_save_all_subjects;

  const grid = $("subjectCheckGrid");
  if (!grid) return;
  grid.innerHTML = "";
  const allSubjects = [...(s.builtin_subjects || []), ...(s.custom_subjects || [])];
  const checkedSet = new Set(s.auto_save_subjects || []);
  const customSet = new Set(s.custom_subjects || []);

  allSubjects.forEach((subj) => {
    const isChecked = checkedSet.has(subj);
    const pill = document.createElement("label");
    pill.className = `subject-pill ${isChecked ? "checked" : ""}`;
    pill.innerHTML = `
      <input type="checkbox" ${isChecked ? "checked" : ""} />
      <span>${escapeHtml(subj)}</span>
      ${customSet.has(subj) ? `<button type="button" class="subject-pill-del" title="删除课程">&times;</button>` : ""}
    `;
    const cb = pill.querySelector("input");
    cb.addEventListener("change", async () => {
      if (cb.checked) checkedSet.add(subj);
      else checkedSet.delete(subj);
      state.subjectCfg.auto_save_subjects = Array.from(checkedSet);
      if (cb.checked && !state.subjectCfg.auto_save_enabled) {
        state.subjectCfg.auto_save_enabled = true;
      }
      await saveSubjectConfig();
    });
    const delBtn = pill.querySelector(".subject-pill-del");
    if (delBtn) {
      delBtn.addEventListener("click", async (e) => {
        e.preventDefault();
        e.stopPropagation();
        state.subjectCfg.custom_subjects = (state.subjectCfg.custom_subjects || []).filter((x) => x !== subj);
        state.subjectCfg.auto_save_subjects = (state.subjectCfg.auto_save_subjects || []).filter((x) => x !== subj);
        await saveSubjectConfig();
      });
    }
    grid.appendChild(pill);
  });
}

async function loadSubjectConfig() {
  try {
    const res = await apiFetch("/api/review/subjects");
    state.subjectCfg = res;
    renderSubjectGrid();
    updateMonitorAutoSaveBadge();
  } catch {
    // ignore
  }
}

async function saveSubjectConfig(showToast = true) {
  try {
    const res = await apiFetch("/api/review/subjects", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        auto_save_enabled: !!state.subjectCfg.auto_save_enabled,
        auto_save_all_subjects: !!state.subjectCfg.auto_save_all_subjects,
        auto_save_subjects: state.subjectCfg.auto_save_subjects || [],
        custom_subjects: state.subjectCfg.custom_subjects || [],
      }),
    });
    state.subjectCfg = res;
    renderSubjectGrid();
    updateMonitorAutoSaveBadge();
    if (showToast) toast("课程自动归档设置已保存", "ok");
  } catch (err) {
    toast(`保存失败：${err.message}`, "err");
  }
}

$("revAutoSaveEnabled")?.addEventListener("change", async (e) => {
  state.subjectCfg.auto_save_enabled = e.target.checked;
  await saveSubjectConfig();
});
$("revAutoSaveAll")?.addEventListener("change", async (e) => {
  state.subjectCfg.auto_save_all_subjects = e.target.checked;
  if (e.target.checked) state.subjectCfg.auto_save_enabled = true;
  await saveSubjectConfig();
});
$("addCustomSubjectBtn")?.addEventListener("click", async () => {
  const input = $("newSubjectInput");
  const name = (input.value || "").trim();
  if (!name) return;
  const all = new Set([...(state.subjectCfg.builtin_subjects || []), ...(state.subjectCfg.custom_subjects || [])]);
  if (!all.has(name)) {
    state.subjectCfg.custom_subjects = [...(state.subjectCfg.custom_subjects || []), name];
  }
  const checked = new Set(state.subjectCfg.auto_save_subjects || []);
  checked.add(name);
  state.subjectCfg.auto_save_subjects = Array.from(checked);
  state.subjectCfg.auto_save_enabled = true;
  input.value = "";
  await saveSubjectConfig();
});

$("reclassifyExistingBtn")?.addEventListener("click", async () => {
  const btn = $("reclassifyExistingBtn");
  if (!confirm("将使用百炼 AI 重新识别“待确认”和旧版宽泛学科分类的题目。已有明确课程名称的题目及人工纠正结果不会被覆盖。继续吗？")) return;
  btn.disabled = true;
  const oldText = btn.textContent;
  btn.textContent = "AI 识别中…";
  try {
    const r = await apiFetch("/api/questions/reclassify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ max_items: 500 }),
    });
    toast(`扫描 ${r.scanned} 题，更新 ${r.updated} 题，确认课程 ${r.classified} 题，待确认 ${r.unconfirmed} 题，失败 ${r.failed} 题`, r.failed ? "err" : "ok");
    loadBankExportSubjects();
    loadBank();
    loadReview();
    loadLogsAndStats();
  } catch (err) {
    toast(`批量重新识别失败：${err.message}`, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = oldText;
  }
});

$("autoSaveExistingBtn")?.addEventListener("click", async () => {
  const r = await apiFetch("/api/review/auto-save-existing", { method: "POST" });
  if (r.stats) renderStats(r.stats);
  loadReview();
  toast(`已按当前勾选课程整理归档 ${r.saved ?? 0} 道已有题目`, "ok");
});

/* ---------- Init ---------- */
loadBankExportSubjects();
refreshHealth();
loadLogsAndStats();
loadSubjectConfig();
connectSSE();
setInterval(refreshHealth, 15000);

/* ---------- Single-Question Rethink Modal ---------- */
async function renderRethinkModelChips(hasImages) {
  const row = $("rethinkModelChips");
  if (!row) return;
  if (!state.modelSnapshot) {
    await loadModelStatus();
  }
  const snap = state.modelSnapshot || {};
  const list = hasImages ? (snap.vision_presets || []) : (snap.text_presets || []);
  const fallback = hasImages
    ? [
        { id: "qwen3-vl-plus", label: "qwen3-vl-plus (推荐)" },
        { id: "qwen-vl-max-latest", label: "qwen-vl-max-latest" },
        { id: "qwen3.5-plus", label: "qwen3.5-plus" },
      ]
    : [
        { id: "qwen4-max", label: "qwen4-max (旗舰)" },
        { id: "qwen3-max", label: "qwen3-max" },
        { id: "qwen-max-latest", label: "qwen-max-latest" },
        { id: "qwen3.5-plus", label: "qwen3.5-plus" },
      ];
  const presets = list.length ? list : fallback;
  row.innerHTML = "";

  const resetChip = document.createElement("button");
  resetChip.type = "button";
  resetChip.className = "chip";
  resetChip.textContent = "沿用默认模型";
  resetChip.onclick = () => {
    $("rethinkModelInput").value = "";
  };
  row.appendChild(resetChip);

  presets.forEach((p) => {
    const id = typeof p === "string" ? p : p.id;
    const label = typeof p === "string" ? p : (p.label || p.id);
    if (!id) return;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip";
    btn.textContent = label;
    btn.onclick = () => {
      $("rethinkModelInput").value = id;
    };
    row.appendChild(btn);
  });
}

async function openRethinkModal(target) {
  state.rethinkTarget = target;
  const item = target.item || {};
  const title = item.title || "";
  const options = item.options || "";
  $("rethinkSummary").textContent = options ? `${title}\n${options}` : title;
  $("rethinkThumbs").innerHTML = renderThumbsHtml(item.image_thumbnails || []);
  $("rethinkThumbs").querySelectorAll(".thumb-wrap").forEach((t) => {
    t.addEventListener("click", () => openLightbox(t.dataset.src));
  });
  $("rethinkOldAnswer").textContent = item.answer || (item.error_msg ? `(原记录失败: ${item.error_msg})` : "(暂无答案)");
  $("rethinkModelInput").value = "";
  $("rethinkBudget").value = "4096";
  $("rethinkHint").value = "";
  const resBox = $("rethinkResultBox");
  resBox.classList.add("hidden");
  resBox.innerHTML = "";
  $("rethinkRunBtn").disabled = false;
  $("rethinkRunBtn").textContent = "开始重新思考并更新答案";
  $("rethinkModal").classList.remove("hidden");
  await renderRethinkModelChips(!!(item.image_thumbnails && item.image_thumbnails.length));
}

$("rethinkModalClose")?.addEventListener("click", () => $("rethinkModal").classList.add("hidden"));
$("rethinkCancel")?.addEventListener("click", () => $("rethinkModal").classList.add("hidden"));
$("rethinkRunBtn")?.addEventListener("click", async () => {
  const target = state.rethinkTarget;
  if (!target) return;
  const btn = $("rethinkRunBtn");
  const model = ($("rethinkModelInput").value || "").trim();
  const budget = parseInt($("rethinkBudget").value || "4096", 10);
  const hint = ($("rethinkHint").value || "").trim();

  btn.disabled = true;
  btn.textContent = "正在深度思考计算中...";
  try {
    const endpoint =
      target.kind === "log"
        ? `/api/logs/${target.logId}/rethink`
        : `/api/questions/${target.qId}/rethink`;
    const r = await apiFetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model: model || null,
        thinking_budget: Number.isNaN(budget) ? 4096 : budget,
        hint,
      }),
    });

    const newItem = r.item || {};
    const box = $("rethinkResultBox");
    box.classList.remove("hidden");
    const imgBadge = r.used_full_images
      ? `<span class="badge badge-vision">已使用磁盘高清原图</span>`
      : newItem.has_images
        ? `<span class="badge badge-cache">旧版记录 · 使用缩略图重算</span>`
        : `<span class="badge">纯文本推理</span>`;
    box.innerHTML = `
      <div class="q-meta" style="margin-bottom:6px;">
        <div class="q-meta-left">
          <span class="badge badge-success">重新思考完成 · ${escapeHtml(newItem.model || "")}</span>
          ${imgBadge}
        </div>
        <span class="muted">${r.latency_ms ?? 0} ms</span>
      </div>
      <div class="rethink-compare">
        <div class="rethink-diff-card"><strong>原答案：</strong>\n${escapeHtml(r.old_answer || "(空)")}</div>
        <div class="rethink-diff-card new"><strong>新答案（已更新缓存）：</strong>\n${escapeHtml(newItem.answer || "")}</div>
      </div>
      ${newItem.analysis ? `<div class="q-analysis" style="margin-top:8px;">新解析：${escapeHtml(newItem.analysis)}</div>` : ""}
    `;
    $("rethinkOldAnswer").textContent = newItem.answer || "";
    if (r.stats) renderStats(r.stats);

    // Sync local UI state immediately
    if (target.item) {
      target.item.answer = newItem.answer;
      target.item.analysis = newItem.analysis;
      target.item.model = newItem.model;
      target.item.subject = newItem.subject;
    }
    loadLogsAndStats();
    if (state.activeTab === "bank") loadBank();
    if (state.activeTab === "review") loadReview();
    toast("重新思考完成，已更新题库答案与缓存", "ok");
  } catch (err) {
    toast(`重新思考失败：${err.message}`, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "再次重新思考";
  }
});

