const state = {
  mode: "architecture",
  scannedFiles: [],
  selectedFiles: new Set(),
  standalonePrompt: "",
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
    state.selectedFiles.clear();
    $("project-path").value = data.project_path;
    $("meta-file-count").textContent = `${data.total_scanned} file văn bản`;
    $("meta-git-status").textContent = data.git_status
      ? `Git: có ${data.git_status.split("\n").length} thay đổi`
      : "Git: sạch / không dùng git";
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
  const userTask = $("user-task").value;
  const extraNotes = $("extra-notes").value;
  const includeTree = $("chk-tree").checked;
  const includeGitDiff = $("chk-diff").checked;
  const saveBundleFile = $("chk-bundle").checked;

  try {
    const data = await api("/api/compile-stage1", {
      method: "POST",
      body: JSON.stringify({
        project_path: projectPath,
        mode: state.mode,
        user_task: userTask,
        extra_notes: extraNotes,
        selected_files: Array.from(state.selectedFiles),
        include_tree: includeTree,
        include_git_diff: includeGitDiff,
        save_bundle_file: saveBundleFile,
        copy_to_clipboard: false,
      }),
    });

    $("stage1-output").value = data.prompt;
    $("stage1-stats").textContent = `${data.char_count.toLocaleString()} ký tự · ~${data.approx_tokens.toLocaleString()} tokens`;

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
        user_task: $("user-task").value,
        stage1_prompt: $("stage1-output").value,
      }),
    });

    state.standalonePrompt = data.standalone_prompt;
    $("stage2-output").value = data.antigravity_prompt;
    $("stage2-preview").value = data.extracted_plan_markdown;
    $("stage2-stats").textContent = `${data.char_count.toLocaleString()} ký tự · ~${data.approx_tokens.toLocaleString()} tokens`;

    const status = $("stage2-status");
    const markerInfo = data.used_structured_markers
      ? "Đã bóc tách đúng khối [ANTIGRAVITY EXECUTION PLAN]."
      : "Không thấy thẻ đánh dấu chuẩn, đã giữ toàn bộ kế hoạch gọn.";
    const pathInfo = data.saved_plan_path ? ` Đã lưu tại ${data.saved_plan_path}.` : "";
    status.textContent = markerInfo + pathInfo;
    status.classList.remove("hidden");

    await copyText(data.antigravity_prompt, "Đã tạo & copy lệnh gửi Antigravity!");
    await loadHistory();
  } catch (err) {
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
      p.textContent = `${s.mode || ""} · ${timeStr}${s.project_path ? " · " + s.project_path : ""}`;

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
        $("stage2-output").value = s.antigravity_prompt || "";
        state.standalonePrompt = s.standalone_prompt || "";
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
