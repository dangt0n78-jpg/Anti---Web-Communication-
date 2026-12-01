const state = {
  mode: "architecture",
  scannedFiles: [],
  gitChangedFiles: [],
  selectedFiles: new Set(),
  standalonePrompt: "",
  lastVerifyResult: null,
};

const $ = (id) => document.getElementById(id);

function showToast(msg) {
  const toast = $("toast");
  toast.textContent = msg;
  toast.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => toast.classList.add("hidden"), 2800);
}

async function api(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json();
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || "Yêu cầu thất bại.");
  }
  return data;
}

async function copyText(text, successMsg = "Đã copy vào clipboard!") {
  if (!text) {
    showToast("Chưa có nội dung để copy.");
    return;
  }
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      await api("/api/clipboard/write", {
        method: "POST",
        body: JSON.stringify({ text }),
      });
    }
    showToast(successMsg);
  } catch {
    await api("/api/clipboard/write", {
      method: "POST",
      body: JSON.stringify({ text }),
    });
    showToast(successMsg);
  }
}

function updateTokenBudget(estimatedTokens, maxTokens, warnings = []) {
  const budget = Math.max(1000, Number(maxTokens) || 16000);
  const tokens = Math.max(0, Number(estimatedTokens) || 0);
  const pct = Math.round((tokens / budget) * 100);
  const clampedPct = Math.min(100, pct);

  const fill = $("token-budget-fill");
  fill.style.width = `${clampedPct}%`;
  fill.classList.remove("warn", "over");
  if (pct >= 100) fill.classList.add("over");
  else if (pct >= 80) fill.classList.add("warn");

  $("token-budget-label").textContent = `${tokens.toLocaleString()} / ${budget.toLocaleString()} tokens (${pct}%)`;

  const warnBox = $("stage1-warnings");
  if (warnings && warnings.length) {
    warnBox.textContent = warnings.join(" ");
    warnBox.classList.remove("hidden");
  } else {
    warnBox.textContent = "";
    warnBox.classList.add("hidden");
  }
}

function renderFileList() {
  const filter = $("file-filter").value.trim().toLowerCase();
  const container = $("file-list");
  container.innerHTML = "";

  const matched = state.scannedFiles.filter((f) =>
    f.rel_path.toLowerCase().includes(filter)
  );

  for (const file of matched.slice(0, 300)) {
    const label = document.createElement("label");
    label.className = "file-item";

    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = state.selectedFiles.has(file.rel_path);
    cb.addEventListener("change", () => {
      if (cb.checked) state.selectedFiles.add(file.rel_path);
      else state.selectedFiles.delete(file.rel_path);
      $("selected-count").textContent = String(state.selectedFiles.size);
    });

    const nameSpan = document.createElement("span");
    nameSpan.textContent = file.rel_path;
    nameSpan.title = file.rel_path;

    const sizeSpan = document.createElement("span");
    sizeSpan.className = "size";
    sizeSpan.textContent =
      file.size_bytes >= 1024
        ? `${(file.size_bytes / 1024).toFixed(1)} KB`
        : `${file.size_bytes} B`;

    label.append(cb, nameSpan, sizeSpan);
    container.appendChild(label);
  }
  $("selected-count").textContent = String(state.selectedFiles.size);
}

async function scanProject() {
  const projectPath = $("project-path").value.trim();
  if (!projectPath) {
    showToast("Vui lòng nhập hoặc chọn thư mục dự án.");
    return;
  }
  try {
    const data = await api("/api/scan-project", {
      method: "POST",
      body: JSON.stringify({ project_path: projectPath }),
    });
    state.scannedFiles = data.files || [];
    state.gitChangedFiles = data.git_changed_files || [];
    state.selectedFiles.clear();
    $("project-path").value = data.project_path;
    $("meta-file-count").textContent = `${data.total_scanned} file văn bản`;
    $("meta-git-status").textContent = state.gitChangedFiles.length
      ? `Git: ${state.gitChangedFiles.length} file đang thay đổi`
      : data.is_git_repo
      ? "Git: sạch"
      : "Không dùng git";
    $("btn-select-git-changed").textContent = `Chọn file Git changed (${state.gitChangedFiles.length})`;
    $("project-meta").classList.remove("hidden");
    $("file-picker-box").classList.remove("hidden");
    renderFileList();
    showToast(`Đã quét ${data.total_scanned} file trong ${data.project_name}`);
  } catch (err) {
    showToast(err.message);
  }
}

async function compileStage1({ openGemini = false, copyResult = false } = {}) {
  const projectPath = $("project-path").value.trim();
  const contextMode = $("context-mode").value;
  const maxTokens = Number($("max-tokens").value) || 16000;
  const userTask = $("user-task").value;
  const extraNotes = $("extra-notes").value;
  const includeTree = $("chk-tree").checked;
  const includeGitDiff = $("chk-diff").checked || $("chk-attach-verify").checked;
  const attachVerify = $("chk-attach-verify").checked;
  const saveBundleFile = $("chk-bundle").checked;

  try {
    const data = await api("/api/compile-stage1", {
      method: "POST",
      body: JSON.stringify({
        project_path: projectPath,
        mode: state.mode,
        context_mode: contextMode,
        max_tokens: maxTokens,
        user_task: userTask,
        extra_notes: extraNotes,
        verify_output: attachVerify ? state.lastVerifyResult : null,
        selected_files: Array.from(state.selectedFiles),
        include_tree: includeTree,
        include_git_diff: includeGitDiff,
        save_bundle_file: saveBundleFile,
        copy_to_clipboard: false,
      }),
    });

    $("stage1-output").value = data.prompt;
    const estTokens = data.estimated_tokens ?? data.approx_tokens ?? 0;
    $("stage1-stats").textContent = `${data.char_count.toLocaleString()} ký tự · ~${estTokens.toLocaleString()} tokens`;
    updateTokenBudget(estTokens, maxTokens, data.warnings || []);

    const bundleNotice = $("bundle-notice");
    if (data.bundle_path) {
      bundleNotice.textContent = `Đã xuất file ngữ cảnh: ${data.bundle_path} — bạn có thể kéo thả file này vào Gemini Web.`;
      bundleNotice.classList.remove("hidden");
    } else {
      bundleNotice.classList.add("hidden");
    }

    if (copyResult) {
      await copyText(data.prompt, "Đã tạo & copy Prompt gửi Gemini Web!");
    } else {
      showToast("Đã tạo Prompt cho Gemini Web!");
    }

    if (openGemini) {
      await api("/api/open-action", {
        method: "POST",
        body: JSON.stringify({ target: "gemini" }),
      });
    }
  } catch (err) {
    showToast(err.message);
  }
}

async function compileStage2() {
  const geminiOutput = $("gemini-response").value;
  const projectPath = $("project-path").value.trim();
  const executionStyle = $("exec-style").value;
  const saveToProject = $("chk-save-plan").checked;

  try {
    const data = await api("/api/compile-stage2", {
      method: "POST",
      body: JSON.stringify({
        gemini_output: geminiOutput,
        project_path: projectPath,
        execution_style: executionStyle,
        save_to_project: saveToProject,
        copy_to_clipboard: false,
        save_history: true,
        mode: state.mode,
        context_mode: $("context-mode").value,
        selected_files: Array.from(state.selectedFiles),
        estimated_tokens: Number($("max-tokens").value) || 0,
        last_verify: state.lastVerifyResult,
        user_task: $("user-task").value,
        stage1_prompt: $("stage1-output").value,
      }),
    });

    state.standalonePrompt = data.standalone_prompt;
    $("stage2-output").value = data.handoff_prompt || data.antigravity_prompt;
    $("stage2-preview").value = data.extracted_plan_markdown;
    const tokens = data.estimated_tokens ?? data.approx_tokens ?? 0;
    $("stage2-stats").textContent = `${data.char_count.toLocaleString()} ký tự · ~${tokens.toLocaleString()} tokens`;

    const qualityWarn = $("plan-quality-warning");
    if (data.missing_sections && data.missing_sections.length) {
      qualityWarn.textContent = `Cảnh báo chất lượng Plan — còn thiếu mục: ${data.missing_sections.join(", ")}. Nên yêu cầu Gemini Web bổ sung để Antigravity không tự dò lại.`;
      qualityWarn.classList.remove("hidden");
    } else {
      qualityWarn.textContent = "";
      qualityWarn.classList.add("hidden");
    }

    if (data.suggested_verify_cmd) {
      $("verify-cmd").value = data.suggested_verify_cmd;
    }

    const status = $("stage2-status");
    const markerInfo = data.used_structured_markers
      ? "Đã bóc tách đúng khối [ANTIGRAVITY EXECUTION PLAN]."
      : "Không thấy thẻ đánh dấu chuẩn, đã giữ toàn bộ kế hoạch gọn.";
    const pathInfo = data.saved_plan_path ? ` Đã lưu tại ${data.saved_plan_path}.` : "";
    status.textContent = markerInfo + pathInfo;
    status.classList.remove("hidden");

    await copyText($("stage2-output").value, "Đã trích xuất & copy Antigravity Handoff!");
    await loadHistory();
  } catch (err) {
    showToast(err.message);
  }
}

async function runVerify() {
  const projectPath = $("project-path").value.trim();
  const command = $("verify-cmd").value.trim();
  if (!projectPath) {
    showToast("Vui lòng chọn thư mục dự án trước khi chạy Verify.");
    return;
  }
  if (!command) {
    showToast("Vui lòng nhập lệnh Verify.");
    return;
  }

  const pill = $("verify-status-pill");
  pill.textContent = "Đang chạy...";
  pill.className = "pill pill-warn";

  try {
    const res = await fetch("/api/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ project_path: projectPath, command }),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || "Chạy Verify thất bại.");
    }

    state.lastVerifyResult = data;
    const outputParts = [
      `Command: ${data.command} | Exit code: ${data.returncode} | ${data.duration_ms} ms`,
    ];
    if (data.stdout) outputParts.push(`--- STDOUT ---\n${data.stdout}`);
    if (data.stderr) outputParts.push(`--- STDERR ---\n${data.stderr}`);
    $("verify-output").value = outputParts.join("\n\n");

    if (data.ok) {
      pill.textContent = `PASS (${data.duration_ms} ms)`;
      pill.className = "pill pill-ok";
      showToast("Verify PASS!");
    } else {
      pill.textContent = `FAIL (exit ${data.returncode})`;
      pill.className = "pill pill-fail";
      showToast("Verify FAIL — có thể bấm đính kèm lỗi về Bước 1.");
    }
  } catch (err) {
    pill.textContent = "Lỗi chạy lệnh";
    pill.className = "pill pill-fail";
    showToast(err.message);
  }
}

async function loadHistory() {
  try {
    const data = await api("/api/history");
    const sessions = data.sessions || [];
    $("history-count").textContent = String(sessions.length);
    const list = $("history-list");
    list.innerHTML = "";

    if (!sessions.length) {
      list.innerHTML = `<p class="empty-state">Chưa có phiên nào được lưu.</p>`;
      return;
    }

    for (const s of sessions) {
      const card = document.createElement("div");
      card.className = "history-item";
      const timeStr = (s.created_at || "").replace("T", " ").slice(0, 16);

      const h4 = document.createElement("h4");
      h4.textContent = s.title || "Phiên làm việc";

      const p = document.createElement("p");
      p.textContent = `${s.mode || ""} · ${s.context_mode || "smart"} · ${timeStr}${s.project_path ? " · " + s.project_path : ""}`;

      const actions = document.createElement("div");
      actions.className = "history-actions";

      const btnLoad = document.createElement("button");
      btnLoad.className = "btn btn-xs btn-primary";
      btnLoad.type = "button";
      btnLoad.textContent = "Nạp lại";
      btnLoad.addEventListener("click", () => {
        $("project-path").value = s.project_path || "";
        $("user-task").value = s.user_task || "";
        $("stage1-output").value = s.stage1_prompt || "";
        $("gemini-response").value = s.gemini_output || "";
        $("stage2-output").value = s.handoff_prompt || s.antigravity_prompt || "";
        state.standalonePrompt = s.standalone_prompt || "";
        if (s.context_mode) $("context-mode").value = s.context_mode;
        if (s.last_verify) state.lastVerifyResult = s.last_verify;
        $("history-drawer").classList.add("hidden");
        showToast("Đã nạp lại phiên cũ.");
      });

      const btnDel = document.createElement("button");
      btnDel.className = "btn btn-xs btn-danger";
      btnDel.type = "button";
      btnDel.textContent = "Xóa";
      btnDel.addEventListener("click", async () => {
        await api(`/api/history/${encodeURIComponent(s.id)}`, { method: "DELETE" });
        await loadHistory();
        showToast("Đã xóa phiên.");
      });

      actions.append(btnLoad, btnDel);
      card.append(h4, p, actions);
      list.appendChild(card);
    }
  } catch (err) {
    showToast(err.message);
  }
}

async function init() {
  try {
    const health = await api("/api/health");
    const agyBadge = $("agy-status");
    if (health.agy_available) {
      agyBadge.textContent = "agy CLI: Đã cài";
      agyBadge.className = "pill pill-ok";
      $("btn-run-agy").classList.remove("hidden");
    } else {
      agyBadge.textContent = "Antigravity App Mode";
      agyBadge.className = "pill pill-muted";
    }
  } catch (err) {
    showToast(err.message);
  }

  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".mode-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.mode = btn.dataset.mode;
    });
  });

  $("btn-browse").addEventListener("click", async () => {
    try {
      const res = await api("/api/browse-folder", { method: "POST", body: "{}" });
      if (res.path) {
        $("project-path").value = res.path;
        await scanProject();
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-scan").addEventListener("click", scanProject);
  $("file-filter").addEventListener("input", renderFileList);
  $("btn-select-git-changed").addEventListener("click", () => {
    if (!state.gitChangedFiles.length) {
      showToast("Không có file Git nào đang thay đổi.");
      return;
    }
    const available = new Set(state.scannedFiles.map((f) => f.rel_path));
    let added = 0;
    for (const f of state.gitChangedFiles) {
      if (available.has(f)) {
        state.selectedFiles.add(f);
        added += 1;
      }
    }
    renderFileList();
    showToast(`Đã chọn ${added} file đang thay đổi trên Git.`);
  });
  $("btn-clear-files").addEventListener("click", () => {
    state.selectedFiles.clear();
    renderFileList();
  });

  $("btn-stage1-compile").addEventListener("click", () =>
    compileStage1({ openGemini: false, copyResult: false })
  );
  $("btn-stage1-go").addEventListener("click", () =>
    compileStage1({ openGemini: true, copyResult: true })
  );
  $("btn-copy-stage1").addEventListener("click", () =>
    copyText($("stage1-output").value)
  );

  $("btn-open-gemini-top").addEventListener("click", async () => {
    await api("/api/open-action", {
      method: "POST",
      body: JSON.stringify({ target: "gemini" }),
    });
  });

  $("btn-open-communicate-dir").addEventListener("click", async () => {
    await api("/api/open-action", {
      method: "POST",
      body: JSON.stringify({
        target: "communicate_folder",
        project_path: $("project-path").value.trim(),
      }),
    });
  });

  $("btn-paste-clipboard").addEventListener("click", async () => {
    try {
      const res = await api("/api/clipboard/read", { method: "POST", body: "{}" });
      if (!res.text) {
        showToast("Clipboard đang trống.");
        return;
      }
      $("gemini-response").value = res.text;
      showToast("Đã lấy kế hoạch từ Clipboard!");
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-stage2-compile").addEventListener("click", compileStage2);
  $("btn-copy-stage2").addEventListener("click", () =>
    copyText($("stage2-output").value)
  );
  $("btn-copy-standalone").addEventListener("click", () =>
    copyText(state.standalonePrompt || $("stage2-preview").value, "Đã copy bản đầy đủ!")
  );

  $("btn-run-verify").addEventListener("click", runVerify);
  $("btn-attach-verify-loop").addEventListener("click", async () => {
    if (!state.lastVerifyResult) {
      showToast("Chưa có kết quả Verify. Hãy bấm Chạy Verify trước.");
      return;
    }
    $("chk-attach-verify").checked = true;
    $("chk-diff").checked = true;
    document.querySelectorAll(".mode-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === "debug_log");
    });
    state.mode = "debug_log";
    if (!$("user-task").value.trim()) {
      $("user-task").value = "Kiểm tra lỗi Verify và Git diff đính kèm, xác định nguyên nhân gốc và xuất kế hoạch sửa gọn.";
    }
    await compileStage1({ openGemini: false, copyResult: true });
  });

  $("btn-run-agy").addEventListener("click", async () => {
    try {
      await api("/api/open-action", {
        method: "POST",
        body: JSON.stringify({
          target: "launch_agy",
          project_path: $("project-path").value.trim(),
        }),
      });
      showToast("Đã mở agy CLI trong thư mục dự án!");
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-toggle-history").addEventListener("click", async () => {
    $("history-drawer").classList.toggle("hidden");
    await loadHistory();
  });
  $("btn-close-history").addEventListener("click", () =>
    $("history-drawer").classList.add("hidden")
  );
  $("btn-shutdown").addEventListener("click", async () => {
    try {
      await api("/api/shutdown", { method: "POST", body: "{}" });
      showToast("Đã tắt server Communicate Bridge. Bạn có thể đóng tab này.");
    } catch (err) {
      showToast(err.message);
    }
  });

  await loadHistory();
}

document.addEventListener("DOMContentLoaded", init);
