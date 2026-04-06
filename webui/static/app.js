const state = {
  currentJobId: null,
  currentJob: null,
  jobs: [],
  topicSuggestions: [],
  topicPickerOpen: false,
  pollHandle: null,
  reportJobId: null,
};


function byId(id) {
  return document.getElementById(id);
}


function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}


function compactLabel(text, limit = 72) {
  const value = String(text ?? "").replace(/\s+/g, " ").trim();
  if (value.length <= limit) {
    return value;
  }
  return `${value.slice(0, limit - 3).trimEnd()}...`;
}


function topicPickerLabel(suggestion) {
  if (!suggestion) {
    return "Mở danh sách topic hot...";
  }
  const title = compactLabel(suggestion.topic, 52);
  return suggestion.search ? `${title} · ${suggestion.search}` : title;
}


function formatElapsed(value) {
  return `${Number(value || 0).toFixed(2)}s`;
}


function statusLabel(status) {
  const mapping = {
    idle: "idle",
    queued: "xếp hàng",
    running: "đang chạy",
    cancelling: "đang hủy",
    cancelled: "đã hủy",
    succeeded: "hoàn tất",
    failed: "thất bại",
  };
  return mapping[status] || status;
}


function flashButton(button, label) {
  if (!button) {
    return;
  }
  const original = button.dataset.originalLabel || button.textContent;
  button.dataset.originalLabel = original;
  button.textContent = label;
  window.setTimeout(() => {
    button.textContent = original;
  }, 1400);
}


function buildSummaryText(summary) {
  if (!summary) {
    return "";
  }

  const items = summary.findings?.length ? summary.findings : (summary.highlights || []);

  const lines = [
    "English brief",
    summary.overviewEn || "",
    "",
    "Tóm tắt tiếng Việt",
    summary.overviewVi || "",
    "",
    "Tóm tắt từng tín hiệu",
  ];

  items.forEach((item, index) => {
    lines.push(`${index + 1}. ${item.sourceEn} / ${item.sourceVi}`);
    lines.push(`   Gốc: ${item.headline || ""}`);
    if (item.headlineVi) {
      lines.push(`   VI title: ${item.headlineVi}`);
    }
    lines.push(`   EN: ${item.summaryEn || item.noteEn || item.detailEn || ""}`);
    lines.push(`   VI: ${item.summaryVi || item.noteVi || item.detailVi || ""}`);
    if (item.url) {
      lines.push(`   ${item.url}`);
    }
  });

  return lines.join("\n").trim();
}


function renderSignalItem(item) {
  const translatedHeadline = item.headlineVi && item.headlineVi !== item.headline
    ? `
      <p class="summary-label">Bản dịch nhanh</p>
      <p class="summary-translated-title"><strong>${escapeHtml(item.headlineVi)}</strong></p>
    `
    : "";
  const metaParts = [item.date, item.score ? `điểm ${item.score}` : ""].filter(Boolean);

  return `
    <article class="summary-item finding-item">
      <div class="finding-head">
        <h4>${escapeHtml(item.sourceVi)} / ${escapeHtml(item.sourceEn)}</h4>
        <span class="chip">${escapeHtml(metaParts.join(" · ") || "signal")}</span>
      </div>
      <p class="summary-label">Tiêu đề gốc</p>
      <p><strong>${escapeHtml(item.headline || "")}</strong></p>
      ${translatedHeadline}
      <p class="summary-label">Đọc lướt EN</p>
      <p class="summary-brief">${escapeHtml(item.summaryEn || item.noteEn || item.detailEn || "")}</p>
      <p class="summary-label">Đọc lướt VI</p>
      <p class="summary-brief">${escapeHtml(item.summaryVi || item.noteVi || item.detailVi || "")}</p>
      ${item.url ? `<p><a href="${escapeHtml(item.url)}" target="_blank" rel="noreferrer">Open source</a></p>` : ""}
    </article>
  `;
}


function renderReportPreview(reportPayload) {
  if (!reportPayload) {
    byId("report-preview").textContent = "Chưa có report để xem.";
    return;
  }

  const markdown = reportPayload.reportMarkdown || reportPayload.contextMarkdown || "Chưa có nội dung report.";
  byId("report-preview").textContent = markdown;
}


function applyTopicSuggestion(suggestion) {
  if (!suggestion) {
    return;
  }
  byId("topic").value = suggestion.topic || "";
  if (suggestion.search) {
    byId("search").value = suggestion.search;
  }
  if (!byId("days").value) {
    byId("days").value = "30";
  }
  byId("topic-picker-label").textContent = topicPickerLabel(suggestion);
  closeTopicPicker();
  byId("topic").focus();
}


function closeTopicPicker() {
  const root = byId("topic-picker");
  const menu = byId("topic-picker-menu");
  const toggle = byId("topic-picker-toggle");
  state.topicPickerOpen = false;
  root?.classList.remove("open");
  if (menu) {
    menu.hidden = true;
  }
  if (toggle) {
    toggle.setAttribute("aria-expanded", "false");
  }
}


function openTopicPicker() {
  const root = byId("topic-picker");
  const menu = byId("topic-picker-menu");
  const toggle = byId("topic-picker-toggle");
  state.topicPickerOpen = true;
  root?.classList.add("open");
  if (menu) {
    menu.hidden = false;
  }
  if (toggle) {
    toggle.setAttribute("aria-expanded", "true");
  }
}


function syncTopicPickerLabel() {
  const currentTopic = byId("topic")?.value?.trim() || "";
  const matched = state.topicSuggestions.find((item) => item.topic === currentTopic) || null;
  byId("topic-picker-label").textContent = topicPickerLabel(matched);
}


function renderTopicSuggestions(suggestions) {
  const pickerGroups = byId("topic-picker-groups");
  const container = byId("topic-suggestions");
  const items = suggestions || [];
  const historyItems = items.filter((item) => item.kind === "history-topic");
  const starterItems = items.filter((item) => item.kind === "starter");
  const signalItems = items.filter((item) => item.kind === "hot-signal");

  const groups = [
    {
      title: "Topic từ history",
      subtitle: "Không dùng model chat riêng, chỉ tổng hợp từ report gần đây.",
      items: historyItems,
    },
    {
      title: "Starter topics",
      subtitle: "Topic mặc định để chạy nhanh khi history còn ít.",
      items: starterItems,
    },
    {
      title: "Hot signals gần đây",
      subtitle: "Trích từ finding điểm cao của các report gần nhất.",
      items: signalItems.slice(0, 6),
    },
  ].filter((group) => group.items.length);

  pickerGroups.innerHTML = groups.length
    ? groups.map((group) => `
        <section class="topic-picker-group">
          <div class="topic-picker-group-head">
            <strong>${escapeHtml(group.title)}</strong>
            <span>${escapeHtml(group.subtitle)}</span>
          </div>
          <div class="topic-picker-option-list">
            ${group.items.map((item) => {
              const index = items.indexOf(item);
              return `
                <button type="button" class="topic-picker-option" data-pick-suggestion="${index}">
                  <span class="topic-picker-option-title">${escapeHtml(compactLabel(item.topic, 72))}</span>
                  <span class="topic-picker-option-meta">${escapeHtml(item.labelVi || item.kind || "AI gợi ý")} · ${escapeHtml(item.search || "x,hn,youtube")}</span>
                </button>
              `;
            }).join("")}
          </div>
        </section>
      `).join("")
    : '<div class="empty-state">Chưa có gợi ý nào.</div>';

  if (!items.length) {
    container.className = "suggestion-grid empty-state";
    container.textContent = "Chưa có gợi ý nào. Hãy chạy vài report rồi bấm Gợi ý hot để hệ thống gom chủ đề đáng chú ý.";
    byId("topic-picker-label").textContent = topicPickerLabel(null);
    return;
  }

  container.className = "suggestion-grid";
  container.innerHTML = items.map((item, index) => `
      <article class="suggestion-card" data-suggestion-index="${index}">
        <div class="suggestion-head">
          <span class="chip">${escapeHtml(item.labelVi || item.kind || "AI gợi ý")}</span>
          <span class="suggestion-search">${escapeHtml(item.search || "x,hn,youtube")}</span>
        </div>
        <strong>${escapeHtml(item.topic)}</strong>
        ${item.topicVi && item.topicVi !== item.topic ? `<p class="suggestion-topic-vi">${escapeHtml(item.topicVi)}</p>` : ""}
        <p class="suggestion-reason">${escapeHtml(item.reasonVi || item.reasonEn || "")}</p>
        <div class="suggestion-footer">
          <span>${escapeHtml((item.sourceLabelsVi || []).join(", ") || "multi-source")}</span>
          <button type="button" class="ghost-button small" data-apply-suggestion="${index}">Dùng chủ đề này</button>
        </div>
      </article>
    `).join("");

  syncTopicPickerLabel();
}


function setStatusClass(status) {
  const statusElement = byId("job-status");
  statusElement.className = `status-${status}`;
  byId("nav-job-status").textContent = statusLabel(status);
}


function renderSummary(summary) {
  if (!summary) {
    byId("summary-en").textContent = "Run a research job to generate an English summary.";
    byId("summary-vi").textContent = "Chạy một job research để tạo bản tóm tắt tiếng Việt.";
    byId("summary-counts").className = "chip-row empty-state";
    byId("summary-counts").textContent = "Chưa có summary.";
    byId("summary-highlights").className = "summary-list empty-state";
    byId("summary-highlights").textContent = "Mỗi tín hiệu sẽ hiện tiêu đề gốc, bản dịch nhanh và phần đọc lướt sau khi job hoàn tất.";
    byId("nav-summary-count").textContent = "0";
    byId("stat-sources").textContent = "0";
    return;
  }

  byId("summary-en").textContent = summary.overviewEn || "No English summary yet.";
  byId("summary-vi").textContent = summary.overviewVi || "Chưa có tóm tắt tiếng Việt.";

  const counts = summary.counts || [];
  byId("summary-counts").className = "chip-row";
  byId("summary-counts").innerHTML = counts.length
    ? counts.map((item) => `<span class="chip">${escapeHtml(item.sourceVi)} · ${escapeHtml(item.count)}</span>`).join("")
    : '<span class="empty-state">Chưa có nguồn nào.</span>';

  const items = summary.findings?.length ? summary.findings : (summary.highlights || []);
  byId("summary-highlights").className = items.length ? "summary-list" : "summary-list empty-state";
  byId("summary-highlights").innerHTML = items.length
    ? items.map(renderSignalItem).join("")
    : "Mỗi tín hiệu sẽ hiện tiêu đề gốc, bản dịch nhanh và phần đọc lướt sau khi job hoàn tất.";

  byId("nav-summary-count").textContent = String(items.length);
  byId("stat-sources").textContent = String(counts.length);
}


function renderJobs(jobs) {
  const container = byId("recent-jobs");
  if (!jobs.length) {
    container.className = "job-list empty-state";
    container.textContent = "Chưa có job nào được chạy.";
    return;
  }

  container.className = "job-list";
  container.innerHTML = jobs
    .map(
      (job) => `
        <article class="job-item ${job.jobId === state.currentJobId ? "active" : ""}" data-job-id="${escapeHtml(job.jobId)}">
          <strong>${escapeHtml(job.title)}</strong>
          <div class="job-meta">
            <span>${escapeHtml(statusLabel(job.status))}</span>
            <span>${formatElapsed(job.elapsedSeconds)}</span>
          </div>
        </article>
      `,
    )
    .join("");
}


function renderStats(jobs, job) {
  const runningCount = jobs.filter((item) => ["queued", "running", "cancelling"].includes(item.status)).length;
  const completedCount = jobs.filter((item) => item.status === "succeeded").length;
  byId("stat-running").textContent = String(runningCount);
  byId("stat-completed").textContent = String(completedCount);
  renderSummary(job ? job.summary : null);
}


function updateCurrentJob(job) {
  state.currentJob = job;
  byId("job-title").textContent = job ? job.title : "Chưa có job nào";
  byId("job-status").textContent = job ? statusLabel(job.status) : "idle";
  byId("job-elapsed").textContent = job ? formatElapsed(job.elapsedSeconds) : "0.00s";
  byId("job-returncode").textContent = job && job.returnCode !== null ? String(job.returnCode) : "-";
  byId("job-output").textContent = job ? job.output || "Đang chạy..." : "Sẵn sàng.";
  byId("cancel-job").disabled = !job || job.status !== "running";
  setStatusClass(job ? job.status : "idle");
  renderStats(state.jobs, job);
}


async function loadReport(jobId, silent = false) {
  const response = await fetch(`/api/jobs/${jobId}/report`);
  if (!response.ok) {
    state.reportJobId = null;
    renderReportPreview(null);
    if (silent) {
      return false;
    }
    throw new Error("Report is not available yet");
  }

  const payload = await response.json();
  state.reportJobId = jobId;
  renderReportPreview(payload);
  return true;
}


async function refreshJobs() {
  const response = await fetch("/api/jobs");
  const payload = await response.json();
  state.jobs = payload.jobs || [];
  renderJobs(state.jobs);
  renderStats(state.jobs, state.currentJob);
}


async function loadTopicSuggestions() {
  const response = await fetch("/api/topic-suggestions?limit=10");
  const payload = await response.json();
  state.topicSuggestions = payload.suggestions || [];
  renderTopicSuggestions(state.topicSuggestions);
}


async function loadJob(jobId, keepPolling = false) {
  const response = await fetch(`/api/jobs/${jobId}`);
  if (!response.ok) {
    state.currentJobId = null;
    updateCurrentJob(null);
    return;
  }

  const job = await response.json();
  state.currentJobId = job.jobId;
  updateCurrentJob(job);
  await refreshJobs();
  await loadReport(job.jobId, true);

  if (!keepPolling && !["queued", "running", "cancelling"].includes(job.status) && state.pollHandle) {
    clearInterval(state.pollHandle);
    state.pollHandle = null;
  }
}


async function pollCurrentJob() {
  if (!state.currentJobId) {
    return;
  }
  await loadJob(state.currentJobId, true);
  if (state.currentJob && !["queued", "running", "cancelling"].includes(state.currentJob.status) && state.pollHandle) {
    clearInterval(state.pollHandle);
    state.pollHandle = null;
  }
}


function startPolling(jobId) {
  state.currentJobId = jobId;
  if (state.pollHandle) {
    clearInterval(state.pollHandle);
  }
  state.pollHandle = setInterval(() => {
    pollCurrentJob().catch((error) => {
      byId("job-output").textContent = `[webui] Poll failed: ${error}`;
    });
  }, 1000);
}


function buildResearchPayload() {
  return {
    action: "research",
    topic: byId("topic").value,
    search: byId("search").value,
    days: byId("days").value,
    quick: byId("quick").checked,
    emit: byId("emit").value,
  };
}


async function createJob(payload) {
  const response = await fetch("/api/jobs", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });

  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error || "Failed to create job");
  }

  state.currentJobId = data.jobId;
  updateCurrentJob(data);
  startPolling(data.jobId);
  await refreshJobs();
}


async function handleAction(action) {
  if (action === "research") {
    await createJob(buildResearchPayload());
    return;
  }

  await createJob({ action });
}


async function cancelCurrentJob() {
  if (!state.currentJobId) {
    return;
  }
  const response = await fetch(`/api/jobs/${state.currentJobId}/cancel`, {
    method: "POST",
  });
  if (response.ok) {
    await pollCurrentJob();
  }
}


function bindUi() {
  document.querySelectorAll("[data-action]").forEach((button) => {
    button.addEventListener("click", async () => {
      byId("job-output").textContent = "Đang khởi chạy job...";
      try {
        await handleAction(button.dataset.action);
      } catch (error) {
        byId("job-output").textContent = `[webui] ${error}`;
      }
    });
  });

  byId("research-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    byId("job-output").textContent = "Đang khởi chạy job research...";
    try {
      await handleAction("research");
    } catch (error) {
      byId("job-output").textContent = `[webui] ${error}`;
    }
  });

  byId("refresh-jobs").addEventListener("click", () => {
    refreshJobs().catch((error) => {
      byId("job-output").textContent = `[webui] Refresh failed: ${error}`;
    });
  });

  byId("refresh-suggestions").addEventListener("click", () => {
    loadTopicSuggestions()
      .then(() => {
        flashButton(byId("refresh-suggestions"), "Đã cập nhật");
      })
      .catch((error) => {
        byId("job-output").textContent = `[webui] Suggestion refresh failed: ${error}`;
      });
  });

  byId("topic-picker-toggle").addEventListener("click", () => {
    if (state.topicPickerOpen) {
      closeTopicPicker();
      return;
    }
    openTopicPicker();
  });

  byId("copy-summary").addEventListener("click", async () => {
    const text = buildSummaryText(state.currentJob && state.currentJob.summary);
    if (!text) {
      flashButton(byId("copy-summary"), "Chưa có summary");
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      flashButton(byId("copy-summary"), "Đã copy");
    } catch (error) {
      byId("job-output").textContent = `[webui] Copy summary failed: ${error}`;
    }
  });

  byId("view-report").addEventListener("click", () => {
    if (!state.currentJobId) {
      flashButton(byId("view-report"), "Chưa có job");
      return;
    }
    loadReport(state.currentJobId)
      .then((available) => {
        flashButton(byId("view-report"), available ? "Đã tải report" : "Chưa có report");
      })
      .catch((error) => {
        byId("job-output").textContent = `[webui] Load report failed: ${error}`;
      });
  });

  byId("cancel-job").addEventListener("click", () => {
    cancelCurrentJob().catch((error) => {
      byId("job-output").textContent = `[webui] Cancel failed: ${error}`;
    });
  });

  byId("recent-jobs").addEventListener("click", (event) => {
    const card = event.target.closest("[data-job-id]");
    if (!card) {
      return;
    }
    loadJob(card.dataset.jobId).catch((error) => {
      byId("job-output").textContent = `[webui] Load job failed: ${error}`;
    });
  });

  byId("topic-suggestions").addEventListener("click", (event) => {
    const button = event.target.closest("[data-apply-suggestion]");
    if (!button) {
      return;
    }
    const index = Number(button.dataset.applySuggestion);
    if (Number.isNaN(index)) {
      return;
    }
    applyTopicSuggestion(state.topicSuggestions[index]);
  });

  byId("topic-picker-groups").addEventListener("click", (event) => {
    const button = event.target.closest("[data-pick-suggestion]");
    if (!button) {
      return;
    }
    const index = Number(button.dataset.pickSuggestion);
    if (Number.isNaN(index)) {
      return;
    }
    applyTopicSuggestion(state.topicSuggestions[index]);
  });

  document.addEventListener("click", (event) => {
    if (!state.topicPickerOpen) {
      return;
    }
    const picker = byId("topic-picker");
    if (picker && !picker.contains(event.target)) {
      closeTopicPicker();
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && state.topicPickerOpen) {
      closeTopicPicker();
    }
  });

  byId("topic").addEventListener("input", () => {
    syncTopicPickerLabel();
  });
}


bindUi();

(async function init() {
  try {
    await loadTopicSuggestions();
    await refreshJobs();
    if (state.jobs.length) {
      await loadJob(state.jobs[0].jobId, true);
    }
  } catch (error) {
    byId("job-output").textContent = `[webui] Initial load failed: ${error}`;
  }
})();