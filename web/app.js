const state = {
  activeTab: "monitor",
  bankPage: 1,
  bankFilter: "all",
  bankSearch: "",
  pgImages: [],
  ocsJsonText: "",
  fetchedModels: [],
  modelSnapshot: null,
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

/* ---------- Tabs ---------- */
document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const tab = btn.dataset.tab;
    state.activeTab = tab;
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b === btn));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
    if (tab === "bank") loadBank();
    if (tab === "ocs") loadOcsConfig();
    if (tab === "bailian") loadConfig();
  });
});

/* ---------- Lightbox ---------- */
function openLightbox(src) {
  $("lightboxImg").src = src;
  $("lightboxModal").classList.remove("hidden");
}
$("lightboxClose").addEventListener("click", () => $("lightboxModal").classList.add("hidden"));
$("lightboxModal").addEventListener("click", (e) => {
  if (e.target === $("lightboxModal")) $("lightboxModal").classList.add("hidden");
});

/* ---------- Stats & Monitor ---------- */
function renderStats(stats) {
  $("statTodayQueries").textContent = stats.today_queries ?? 0;
  $("statImageQueries").textContent = stats.image_queries ?? 0;
  $("statCacheRate").textContent = `${stats.cache_hit_rate ?? 0}%`;
  $("statTotalQuestions").textContent = stats.total_questions ?? 0;
  $("statTotalTokens").textContent = (stats.total_tokens ?? 0).toLocaleString();
}

function renderThumbsHtml(thumbs) {
  if (!Array.isArray(thumbs) || thumbs.length === 0) return "";
  return `<div class="q-thumbs">${thumbs
    .map(
      (src, i) => `
      <div class="thumb-wrap" data-src="${escapeHtml(src)}">
        <span class="thumb-tag">[图片${i + 1}]</span>
        <img src="${escapeHtml(src)}" alt="图片${i + 1}" />
      </div>`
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

  div.innerHTML = `
    <div class="q-meta">
      <div class="q-meta-left">
        <span class="badge">${escapeHtml(typeLabel)}</span>
        ${imgBadge}
        ${cacheBadge}
        ${statusBadge}
      </div>
      <div class="q-meta-right muted">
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

/* ---------- Local Bank ---------- */
async function loadBank() {
  try {
    const params = new URLSearchParams({
      search: state.bankSearch,
      filter: state.bankFilter,
      page: String(state.bankPage),
      page_size: "15",
    });
    const res = await apiFetch(`/api/questions?${params.toString()}`);
    const list = $("bankList");
    list.innerHTML = "";
    if (!res.items.length) {
      list.innerHTML = `<div class="empty-state">暂无匹配的题目</div>`;
      $("bankPagination").innerHTML = "";
      return;
    }

    res.items.forEach((item) => {
      const div = document.createElement("div");
      div.className = "q-item";
      const typeLabel = TYPE_NAMES[item.q_type] || item.q_type;
      div.innerHTML = `
        <div class="q-meta">
          <div class="q-meta-left">
            <span class="badge">${escapeHtml(typeLabel)}</span>
            ${item.has_images ? `<span class="badge badge-vision">含图 ×${item.image_count}</span>` : ""}
            <span class="badge">${escapeHtml(item.model || item.source)}</span>
            <span class="muted">命中 ${item.hit_count ?? 0} 次</span>
          </div>
          <div class="q-meta-right">
            <button class="btn btn-secondary btn-sm edit-btn">编辑</button>
            <button class="btn btn-danger-ghost btn-sm del-btn">删除</button>
          </div>
        </div>
        <div class="q-title">${escapeHtml(item.title)}</div>
        ${item.options ? `<div class="q-options">${escapeHtml(item.options)}</div>` : ""}
        ${renderThumbsHtml(item.image_thumbnails)}
        <div class="q-answer">答案：${escapeHtml(item.answer)}</div>
        ${item.analysis ? `<div class="q-analysis">解析：${escapeHtml(item.analysis)}</div>` : ""}
      `;
      div.querySelectorAll(".thumb-wrap").forEach((t) =>
        t.addEventListener("click", () => openLightbox(t.dataset.src))
      );
      div.querySelector(".edit-btn").addEventListener("click", () => openQuestionModal(item));
      div.querySelector(".del-btn").addEventListener("click", async () => {
        if (!confirm("删除该题目？")) return;
        await apiFetch(`/api/questions/${item.id}`, { method: "DELETE" });
        loadBank();
        loadLogsAndStats();
        toast("已删除", "ok");
      });
      list.appendChild(div);
    });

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
    loadBank();
    loadLogsAndStats();
    toast("保存成功", "ok");
  } catch (err) {
    toast(err.message, "err");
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
  loadBank();
  loadLogsAndStats();
  toast("题库已清空", "ok");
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
    $("cfgMinDim").value = cfg.min_image_dimension ?? 28;
    $("cfgMaxDim").value = cfg.max_image_dimension ?? 1536;
    $("cfgTemp").value = cfg.temperature ?? 0.1;
    $("cfgConcurrency").value = cfg.max_concurrency ?? 3;
    $("cfgTimeout").value = cfg.timeout_seconds ?? 45;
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
    min_image_dimension: Number($("cfgMinDim").value) || 28,
    max_image_dimension: Number($("cfgMaxDim").value) || 1536,
    temperature: Number($("cfgTemp").value),
    max_concurrency: Number($("cfgConcurrency").value) || 3,
    timeout_seconds: Number($("cfgTimeout").value) || 45,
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

/* ---------- Init ---------- */
refreshHealth();
loadLogsAndStats();
connectSSE();
setInterval(refreshHealth, 15000);
