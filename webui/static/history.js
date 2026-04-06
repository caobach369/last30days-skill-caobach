const historyState = {
  items: [],
  page: 1,
  pageSize: window.LAST30DAYS_HISTORY?.defaultPageSize || 12,
  totalPages: 1,
  totalItems: 0,
  selectedJobId: null,
  selectedJob: null,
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


function buildSummaryText(summary) {
  if (!summary) {
    return "";
  }

  const lines = [summary.overviewEn || "", "", summary.overviewVi || "", ""];
  (summary.findings || []).forEach((item, index) => {
    lines.push(`${index + 1}. ${item.sourceEn} / ${item.sourceVi}`);
    lines.push(`Gốc: ${item.headline || ""}`);
    if (item.headlineVi) {
      lines.push(`VI title: ${item.headlineVi}`);
    }
    lines.push(`EN: ${item.summaryEn || item.detailEn || ""}`);
    lines.push(`VI: ${item.summaryVi || item.detailVi || ""}`);
    if (item.url) {
      lines.push(item.url);
    }
    lines.push("");
  });

  return lines.join("\n").trim();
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
      <p class="summary-brief">${escapeHtml(item.summaryEn || item.detailEn || "")}</p>
      <p class="summary-label">Đọc lướt VI</p>
      <p class="summary-brief">${escapeHtml(item.summaryVi || item.detailVi || "")}</p>
      ${item.url ? `<p><a href="${escapeHtml(item.url)}" target="_blank" rel="noreferrer">Open source</a></p>` : ""}
    </article>
  `;
}


function renderSummary(summary) {
  if (!summary) {
    byId("history-summary-en").textContent = "Chọn một báo cáo để xem summary.";
    byId("history-summary-vi").textContent = "Chọn một báo cáo để xem summary.";
    byId("history-summary-counts").className = "chip-row empty-state";
    byId("history-summary-counts").textContent = "Chưa có summary.";
    byId("history-findings").className = "summary-list empty-state";
    byId("history-findings").textContent = "Chưa có nội dung chi tiết.";
    return;
  }

  byId("history-summary-en").textContent = summary.overviewEn || "";
  byId("history-summary-vi").textContent = summary.overviewVi || "";

  const counts = summary.counts || [];
  byId("history-summary-counts").className = "chip-row";
  byId("history-summary-counts").innerHTML = counts.length
    ? counts.map((item) => `<span class="chip">${escapeHtml(item.sourceVi)} · ${escapeHtml(item.count)}</span>`).join("")
    : '<span class="empty-state">Chưa có nguồn nào.</span>';

  const findings = summary.findings || [];
  byId("history-findings").className = findings.length ? "summary-list" : "summary-list empty-state";
  byId("history-findings").innerHTML = findings.length
    ? findings.map(renderSignalItem).join("")
    : "Chưa có nội dung chi tiết.";
}


function renderHistoryList(items) {
  const container = byId("history-list");
  if (!items.length) {
    container.className = "history-list empty-state";
    container.textContent = "Không có báo cáo phù hợp với bộ lọc hiện tại.";
    return;
  }

  container.className = "history-list";
  container.innerHTML = items.map((item) => `
      <article class="history-row ${item.jobId === historyState.selectedJobId ? "active" : ""}" data-job-id="${escapeHtml(item.jobId)}">
        <div class="history-row-head">
          <strong>${escapeHtml(item.title)}</strong>
          <span class="chip">${escapeHtml(statusLabel(item.status))}</span>
        </div>
        <div class="history-row-meta">
          <span>${escapeHtml(item.action || "research")}</span>
          <span>${formatElapsed(item.elapsedSeconds)}</span>
          <span>${item.summary ? `${escapeHtml((item.summary.counts || []).length)} nguồn` : "chưa có summary"}</span>
        </div>
        <p>${escapeHtml(item.outputPreview || item.summary?.overviewVi || "Chưa có phần mô tả nhanh.")}</p>
      </article>
    `).join("");
}


function renderStats(stats) {
  byId("history-total").textContent = String(stats.total || 0);
  byId("history-completed").textContent = String(stats.completed || 0);
  byId("history-running").textContent = String(stats.running || 0);
  byId("history-failed").textContent = String(stats.failed || 0);
}


function renderPagination(pagination) {
  historyState.page = pagination.page;
  historyState.pageSize = pagination.pageSize;
  historyState.totalPages = pagination.totalPages;
  historyState.totalItems = pagination.totalItems;
  byId("history-page-info").textContent = `Trang ${pagination.page} / ${pagination.totalPages} · ${pagination.totalItems} báo cáo`;
  byId("history-prev").disabled = !pagination.hasPrev;
  byId("history-next").disabled = !pagination.hasNext;
}


async function fetchHistory() {
  const params = new URLSearchParams({
    page: String(historyState.page),
    pageSize: String(historyState.pageSize),
  });

  const query = byId("filter-query").value.trim();
  const status = byId("filter-status").value;
  const action = byId("filter-action").value;
  if (query) {
    params.set("query", query);
  }
  if (status) {
    params.set("status", status);
  }
  if (action) {
    params.set("action", action);
  }

  const response = await fetch(`/api/history?${params.toString()}`);
  const payload = await response.json();
  historyState.items = payload.items || [];
  renderHistoryList(historyState.items);
  renderPagination(payload.pagination);
  renderStats(payload.stats || {});

  if (historyState.items.length && !historyState.items.some((item) => item.jobId === historyState.selectedJobId)) {
    await loadDetail(historyState.items[0].jobId);
  }
}


async function loadDetail(jobId) {
  const response = await fetch(`/api/jobs/${jobId}`);
  if (!response.ok) {
    return;
  }

  const job = await response.json();
  historyState.selectedJobId = job.jobId;
  historyState.selectedJob = job;
  byId("detail-title").textContent = job.title || "-";
  byId("detail-status").textContent = statusLabel(job.status);
  byId("detail-action").textContent = job.action || "-";
  byId("detail-elapsed").textContent = formatElapsed(job.elapsedSeconds);
  byId("detail-returncode").textContent = job.returnCode !== null ? String(job.returnCode) : "-";
  renderSummary(job.summary);
  renderHistoryList(historyState.items);
  await loadReport(job.jobId, true);
}


async function loadReport(jobId, silent = false) {
  const response = await fetch(`/api/jobs/${jobId}/report`);
  if (!response.ok) {
    byId("history-report-preview").textContent = "Chưa có report để xem.";
    if (silent) {
      return false;
    }
    throw new Error("Report is not available yet");
  }

  const payload = await response.json();
  byId("history-report-preview").textContent = payload.reportMarkdown || payload.contextMarkdown || "Chưa có report để xem.";
  return true;
}


function bindUi() {
  byId("history-filter-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    historyState.page = 1;
    await fetchHistory();
  });

  byId("filter-reset").addEventListener("click", async () => {
    byId("filter-query").value = "";
    byId("filter-status").value = "";
    byId("filter-action").value = "";
    byId("filter-page-size").value = String(window.LAST30DAYS_HISTORY?.defaultPageSize || 12);
    historyState.page = 1;
    historyState.pageSize = Number(byId("filter-page-size").value || 12);
    await fetchHistory();
  });

  byId("filter-page-size").addEventListener("change", async () => {
    historyState.page = 1;
    historyState.pageSize = Number(byId("filter-page-size").value || 12);
    await fetchHistory();
  });

  byId("history-prev").addEventListener("click", async () => {
    if (historyState.page <= 1) {
      return;
    }
    historyState.page -= 1;
    await fetchHistory();
  });

  byId("history-next").addEventListener("click", async () => {
    if (historyState.page >= historyState.totalPages) {
      return;
    }
    historyState.page += 1;
    await fetchHistory();
  });

  byId("history-list").addEventListener("click", async (event) => {
    const card = event.target.closest("[data-job-id]");
    if (!card) {
      return;
    }
    await loadDetail(card.dataset.jobId);
  });

  byId("history-copy-summary").addEventListener("click", async () => {
    const text = buildSummaryText(historyState.selectedJob && historyState.selectedJob.summary);
    if (!text) {
      flashButton(byId("history-copy-summary"), "Chưa có summary");
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      flashButton(byId("history-copy-summary"), "Đã copy");
    } catch (error) {
      byId("history-report-preview").textContent = `[history] Copy summary failed: ${error}`;
    }
  });

  byId("history-load-report").addEventListener("click", async () => {
    if (!historyState.selectedJobId) {
      flashButton(byId("history-load-report"), "Chưa chọn báo cáo");
      return;
    }
    try {
      const available = await loadReport(historyState.selectedJobId);
      flashButton(byId("history-load-report"), available ? "Đã tải report" : "Chưa có report");
    } catch (error) {
      byId("history-report-preview").textContent = `[history] Load report failed: ${error}`;
    }
  });
}


bindUi();
fetchHistory().catch((error) => {
  byId("history-list").textContent = `[history] Initial load failed: ${error}`;
});