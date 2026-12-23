/* Cloud Phone Web UI application controller. */
(function (global) {
  "use strict";

  const api = new global.CloudPhoneAPI();
  const state = {
    me: null,
    activePage: "my-devices",
    activeAdminTab: "users",
    currentSession: null,
    streamClient: null,
    cache: { users: [], devices: [], profiles: [], assignments: [], workers: [] },
  };

  const $ = (id) => document.getElementById(id);

  function esc(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtTime(iso) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleString("vi-VN");
    } catch (_err) {
      return String(iso);
    }
  }

  function badge(text, cls) {
    const k = cls || String(text || "muted").toLowerCase().replace(/[^a-z0-9_-]/g, "");
    return `<span class="badge badge-${esc(k)}">${esc(text)}</span>`;
  }

  function toast(msg, kind) {
    const el = document.createElement("div");
    el.className = "toast " + (kind || "");
    el.textContent = msg;
    $("toast-container").appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  function hasAdminAccess(me) {
    if (!me) return false;
    const adminPerms = ["user.manage", "assignment.manage", "profile.manage", "worker.manage", "device.create"];
    return me.role === "admin" || (me.permissions || []).some((p) => adminPerms.includes(p));
  }

  function showLogin(errorMsg) {
    closeActiveStream(false);
    $("view-app").classList.add("hidden");
    $("view-login").classList.remove("hidden");
    $("cfg-api-base").value = api.apiBase;
    $("cfg-gw-base").value = api.gatewayBase;
    const errEl = $("login-error");
    if (errorMsg) {
      errEl.textContent = errorMsg;
      errEl.classList.remove("hidden");
    } else {
      errEl.classList.add("hidden");
    }
  }

  function showApp() {
    $("view-login").classList.add("hidden");
    $("view-app").classList.remove("hidden");
    $("user-badge").textContent = `${state.me.username} (${state.me.role})`;
    $("nav-admin-btn").classList.toggle("hidden", !hasAdminAccess(state.me));
    switchPage("my-devices");
  }

  function switchPage(page) {
    if (state.activePage === "stream" && page !== "stream") {
      closeActiveStream(true);
    }
    state.activePage = page;
    for (const p of ["my-devices", "stream", "admin"]) {
      $("page-" + p).classList.toggle("hidden", p !== page);
    }
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.page === page);
    });
    if (page === "my-devices") loadMyDevices();
    if (page === "admin") loadAdminTab(state.activeAdminTab);
  }

  // ---------------------------------------------------------------- My Devices
  async function refreshCapacity() {
    const el = $("pool-badge");
    try {
      const c = await api.capacity();
      const full = c.max > 0 && c.active >= c.max;
      el.textContent = `Đang chạy ${c.active}/${c.max > 0 ? c.max : "∞"}`;
      el.className = "badge " + (full ? "badge-error" : "badge-running");
      el.title = c.idle_stop_minutes > 0 ? `Máy rảnh ${c.idle_stop_minutes} phút sẽ tự tắt` : "";
    } catch (err) {
      el.textContent = "";
    }
  }

  async function loadMyDevices() {
    const grid = $("my-devices-grid");
    grid.innerHTML = `<div class="muted">Đang tải danh sách máy...</div>`;
    refreshCapacity();
    try {
      const devices = await api.myDevices();
      if (!devices.length) {
        grid.innerHTML = `<div class="card muted">Bạn chưa được giao máy ảo nào. Liên hệ quản trị viên để được cấp quyền.</div>`;
        return;
      }
      grid.innerHTML = devices.map((d) => {
        const perms = d.perms || [];
        const canControl = perms.includes("control");
        const canPower = perms.includes("power");
        const canReset = perms.includes("reset");
        const running = d.state === "running";
        const transitional = d.state === "starting" || d.state === "stopping" || d.state === "resetting";
        return `
          <article class="device-card" data-device-id="${esc(d.id)}">
            <div class="device-card-head">
              <span class="device-name">${esc(d.name)}</span>
              ${badge(d.state)}
            </div>
            <div class="muted">Worker: <span class="mono">${esc(d.worker || "chưa gán")}</span></div>
            <div class="perm-list">${perms.map((p) => badge(p, "muted")).join("")}</div>
            <div class="row-gap">
              ${canControl ? `<button type="button" class="btn btn-primary btn-sm" data-open-mode="control" data-dev-id="${esc(d.id)}" data-dev-name="${esc(d.name)}" ${running ? "" : "disabled"}>Mở (Điều khiển)</button>` : ""}
              <button type="button" class="btn btn-secondary btn-sm" data-open-mode="view" data-dev-id="${esc(d.id)}" data-dev-name="${esc(d.name)}" ${running ? "" : "disabled"}>Xem (View)</button>
              ${canPower && !running ? `<button type="button" class="btn btn-ghost btn-sm" data-dev-action="start" data-dev-id="${esc(d.id)}" ${transitional ? "disabled" : ""}>Bật</button>` : ""}
              ${canPower && running ? `<button type="button" class="btn btn-ghost btn-sm" data-dev-action="stop" data-dev-id="${esc(d.id)}">Tắt</button>` : ""}
              ${canReset ? `<button type="button" class="btn btn-ghost btn-sm" data-dev-action="reset" data-dev-id="${esc(d.id)}">Reset</button>` : ""}
            </div>
          </article>
        `;
      }).join("");
    } catch (err) {
      handleApiError(err, grid);
    }
  }

  async function openDeviceStream(deviceId, deviceName, mode) {
    try {
      const sess = await api.openSession(deviceId, mode);
      state.currentSession = { ...sess, deviceId, deviceName, mode };
      switchPage("stream");

      $("stream-device-name").textContent = deviceName;
      $("stream-mode-badge").textContent = mode.toUpperCase();
      $("stream-mode-badge").className = "badge " + (mode === "control" ? "badge-running" : "badge-muted");
      $("stream-log").textContent = "";
      $("stream-stats").textContent = "0 frames · 0 KB";
      $("stream-meta").innerHTML = `
        <dt>Session ID</dt><dd class="mono">${esc(sess.session_id)}</dd>
        <dt>Device ID</dt><dd class="mono">${esc(deviceId)}</dd>
        <dt>Gateway</dt><dd class="mono">${esc(sess.gateway_url)}</dd>
        <dt>Quyền</dt><dd>${esc((sess.perms || []).join(", "))}</dd>
      `;

      const canControl = (sess.perms || []).includes("control");
      toggleStreamControls(canControl);

      if (!state.streamClient) {
        state.streamClient = new global.StreamClient($("stream-canvas"), {
          onLog: (line) => {
            const box = $("stream-log");
            const ts = new Date().toLocaleTimeString("vi-VN");
            box.textContent += `[${ts}] ${line}\n`;
            box.scrollTop = box.scrollHeight;
          },
          onStatus: (cls, text) => {
            const el = $("stream-status-badge");
            el.textContent = text;
            el.className = "badge " + (cls === "connected" ? "badge-running" : cls === "connecting" ? "badge-starting" : "badge-muted");
          },
          onStats: (frames, bytes) => {
            $("stream-stats").textContent = `${frames} frames · ${(bytes / 1024).toFixed(1)} KB`;
          },
          onReady: (msg) => {
            toggleStreamControls(Boolean(msg.can_control));
          },
        });
      }

      const wsUrl = api.buildWsUrl(sess.gateway_url);
      state.streamClient.connect(wsUrl, sess.stream_token, deviceName);
    } catch (err) {
      toast("Không mở được phiên: " + err.message, "error");
    }
  }

  function toggleStreamControls(enabled) {
    $("stream-readonly-note").classList.toggle("hidden", enabled);
    $("stream-controls").querySelectorAll("button").forEach((b) => { b.disabled = !enabled; });
    $("stream-text-input").disabled = !enabled;
    $("stream-text-form").querySelector("button").disabled = !enabled;
  }

  function closeActiveStream(notifyApi) {
    if (state.streamClient) state.streamClient.disconnect();
    const sess = state.currentSession;
    state.currentSession = null;
    if (notifyApi && sess && sess.session_id) {
      api.closeSession(sess.session_id).catch(() => {});
    }
  }

  // ---------------------------------------------------------------- Admin
  function switchAdminTab(tab) {
    state.activeAdminTab = tab;
    document.querySelectorAll("#admin-tabs .tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tab);
    });
    for (const t of ["users", "devices", "profiles", "assignments", "workers", "audit"]) {
      $("tab-" + t).classList.toggle("hidden", t !== tab);
    }
    loadAdminTab(tab);
  }

  async function loadAdminTab(tab) {
    try {
      if (tab === "users") await renderUsers();
      else if (tab === "devices") await renderDevicesAdmin();
      else if (tab === "profiles") await renderProfiles();
      else if (tab === "assignments") await renderAssignments();
      else if (tab === "workers") await renderWorkers();
      else if (tab === "audit") await renderAudit();
    } catch (err) {
      toast("Lỗi tải dữ liệu: " + err.message, "error");
    }
  }

  async function renderUsers() {
    const users = await api.listUsers();
    state.cache.users = users;
    $("tbody-users").innerHTML = users.map((u) => {
      const nextStatus = u.status === "active" ? "disabled" : "active";
      const label = u.status === "active" ? "Khóa" : "Mở khóa";
      const isSelf = state.me && state.me.id === u.id;
      return `
        <tr>
          <td><strong>${esc(u.username)}</strong></td>
          <td>${esc(u.display_name || "—")}</td>
          <td>${badge(u.role, "muted")}</td>
          <td>${badge(u.status)}</td>
          <td>${esc(fmtTime(u.last_login_at))}</td>
          <td>
            <button type="button" class="btn btn-sm ${u.status === "active" ? "btn-danger" : "btn-secondary"}"
                    data-user-toggle="${esc(u.id)}" data-next-status="${nextStatus}" ${isSelf ? "disabled" : ""}>${label}</button>
          </td>
        </tr>
      `;
    }).join("") || `<tr><td colspan="6" class="muted">Chưa có người dùng.</td></tr>`;
  }

  async function renderDevicesAdmin() {
    const [devices, profiles, workers] = await Promise.all([
      api.listDevices(),
      api.listProfiles().catch(() => []),
      api.listWorkers().catch(() => []),
    ]);
    state.cache.devices = devices;
    state.cache.profiles = profiles;
    state.cache.workers = workers;

    $("dev-profile-select").innerHTML = profiles.length
      ? profiles.map((p) => `<option value="${esc(p.id)}">${esc(p.name)} (Android ${esc(p.android_version)})</option>`).join("")
      : `<option value="">— Tạo profile trước —</option>`;

    $("dev-worker-select").innerHTML = `<option value="">Worker: Tự động</option>` +
      workers.map((w) => `<option value="${esc(w.id)}">${esc(w.name)} (${esc(w.status)})</option>`).join("");

    $("tbody-devices").innerHTML = devices.map((d) => `
      <tr>
        <td><strong>${esc(d.name)}</strong><div class="mono muted">${esc(d.id)}</div></td>
        <td>${badge(d.state)}</td>
        <td class="mono">${esc(d.worker || "—")}</td>
        <td>${(d.perms || []).map((p) => badge(p, "muted")).join(" ")}</td>
        <td class="row-gap">
          <button type="button" class="btn btn-sm btn-secondary" data-dev-action="start" data-dev-id="${esc(d.id)}">Start</button>
          <button type="button" class="btn btn-sm btn-secondary" data-dev-action="stop" data-dev-id="${esc(d.id)}">Stop</button>
          <button type="button" class="btn btn-sm btn-secondary" data-dev-action="reset" data-dev-id="${esc(d.id)}">Reset</button>
          <button type="button" class="btn btn-sm btn-danger" data-dev-delete="${esc(d.id)}" data-dev-name="${esc(d.name)}">Xóa</button>
        </td>
      </tr>
    `).join("") || `<tr><td colspan="5" class="muted">Chưa có máy ảo nào.</td></tr>`;
  }

  async function renderProfiles() {
    const profiles = await api.listProfiles();
    state.cache.profiles = profiles;
    $("tbody-profiles").innerHTML = profiles.map((p) => {
      const model = (p.spec && p.spec.build && p.spec.build.model) || "—";
      return `
        <tr>
          <td><strong>${esc(p.name)}</strong></td>
          <td>${esc(p.android_version)}</td>
          <td class="mono">${esc(model)}</td>
          <td>v${esc(p.version)}</td>
          <td>
            <button type="button" class="btn btn-sm btn-danger" data-profile-archive="${esc(p.id)}">Lưu trữ</button>
          </td>
        </tr>
      `;
    }).join("") || `<tr><td colspan="5" class="muted">Chưa có profile nào.</td></tr>`;
  }

  async function renderAssignments() {
    const [assignments, users, devices] = await Promise.all([
      api.listAssignments(),
      api.listUsers().catch(() => state.cache.users),
      api.listDevices().catch(() => state.cache.devices),
    ]);
    state.cache.assignments = assignments;
    state.cache.users = users;
    state.cache.devices = devices;

    const userById = Object.fromEntries(users.map((u) => [u.id, u]));
    const devById = Object.fromEntries(devices.map((d) => [d.id, d]));

    $("assign-user-select").innerHTML = users.length
      ? users.map((u) => `<option value="${esc(u.id)}">${esc(u.username)} (${esc(u.role)})</option>`).join("")
      : `<option value="">— Không có user —</option>`;

    $("assign-device-picker").innerHTML = devices.length
      ? devices.map((d) => `
          <label class="picker-item">
            <input type="checkbox" name="assign_device" value="${esc(d.id)}">
            <span><strong>${esc(d.name)}</strong> <small class="muted">${esc(d.state)}</small></span>
          </label>
        `).join("")
      : `<span class="muted">Chưa có máy ảo.</span>`;

    $("tbody-assignments").innerHTML = assignments.map((a) => {
      const devName = devById[a.device_id] ? devById[a.device_id].name : a.device_id;
      const subject = a.user_id
        ? (userById[a.user_id] ? userById[a.user_id].username : a.user_id)
        : ("group:" + a.group_id);
      const hasCtrl = (a.perms || []).includes("control");
      return `
        <tr>
          <td><strong>${esc(devName)}</strong></td>
          <td>${esc(subject)}</td>
          <td>${(a.perms || []).map((p) => badge(p, "muted")).join(" ")}</td>
          <td>${esc(fmtTime(a.granted_at))}</td>
          <td class="row-gap">
            ${hasCtrl ? `<button type="button" class="btn btn-sm btn-secondary" data-assign-viewonly="${esc(a.id)}">Hạ còn view</button>` : ""}
            <button type="button" class="btn btn-sm btn-danger" data-assign-revoke="${esc(a.id)}">Thu hồi</button>
          </td>
        </tr>
      `;
    }).join("") || `<tr><td colspan="5" class="muted">Chưa có phân quyền gán máy nào.</td></tr>`;
  }

  async function renderWorkers() {
    const workers = await api.listWorkers();
    state.cache.workers = workers;
    $("tbody-workers").innerHTML = workers.map((w) => `
      <tr>
        <td><strong>${esc(w.name)}</strong></td>
        <td class="mono">${esc(w.address || "—")}</td>
        <td>${esc(w.backend)}</td>
        <td>${esc(w.capacity_slots)}</td>
        <td>${badge(w.status)}</td>
        <td>${esc(fmtTime(w.last_heartbeat_at))}</td>
        <td>
          <button type="button" class="btn btn-sm btn-secondary" data-worker-drain="${esc(w.id)}" ${w.status === "draining" ? "disabled" : ""}>Drain</button>
        </td>
      </tr>
    `).join("") || `<tr><td colspan="7" class="muted">Chưa đăng ký worker nào.</td></tr>`;
  }

  async function renderAudit() {
    const form = $("form-audit-filter");
    const fd = new FormData(form);
    const rows = await api.listAudit({
      action: String(fd.get("action") || "").trim(),
      result: String(fd.get("result") || "").trim(),
      limit: Number(fd.get("limit") || 100),
    });
    $("tbody-audit").innerHTML = rows.map((r) => `
      <tr>
        <td class="mono">${esc(fmtTime(r.ts))}</td>
        <td class="mono">${esc(r.action)}</td>
        <td>${badge(r.result)}</td>
        <td class="mono">${esc(r.actor_ip || "—")}</td>
        <td class="mono">${esc(r.target_type ? `${r.target_type}:${r.target_id || ""}` : "—")}</td>
        <td class="mono">${esc(r.detail ? JSON.stringify(r.detail) : "—")}</td>
      </tr>
    `).join("") || `<tr><td colspan="6" class="muted">Không có bản ghi audit phù hợp.</td></tr>`;
  }

  function handleApiError(err, targetEl) {
    if (err.status === 401) {
      api.setToken("");
      showLogin("Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.");
      return;
    }
    if (targetEl) targetEl.innerHTML = `<div class="alert alert-error">${esc(err.message)}</div>`;
    toast(err.message, "error");
  }

  // ---------------------------------------------------------------- Event wiring
  function wireEvents() {
    $("login-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      api.setEndpoints($("cfg-api-base").value, $("cfg-gw-base").value);
      $("login-error").classList.add("hidden");
      $("login-submit").disabled = true;
      try {
        await api.login($("login-username").value.trim(), $("login-password").value);
        state.me = await api.me();
        $("login-password").value = "";
        showApp();
      } catch (err) {
        $("login-error").textContent = err.message;
        $("login-error").classList.remove("hidden");
      } finally {
        $("login-submit").disabled = false;
      }
    });

    $("logout-btn").addEventListener("click", async () => {
      closeActiveStream(true);
      await api.logout();
      state.me = null;
      showLogin();
    });

    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchPage(btn.dataset.page));
    });

    $("refresh-my-devices").addEventListener("click", loadMyDevices);
    $("admin-refresh-btn").addEventListener("click", () => loadAdminTab(state.activeAdminTab));

    // My Devices click delegation
    $("my-devices-grid").addEventListener("click", async (ev) => {
      const openBtn = ev.target.closest("[data-open-mode]");
      if (openBtn) {
        await openDeviceStream(openBtn.dataset.devId, openBtn.dataset.devName, openBtn.dataset.openMode);
        return;
      }
      const actBtn = ev.target.closest("[data-dev-action]");
      if (actBtn) {
        try {
          await api.deviceAction(actBtn.dataset.devId, actBtn.dataset.devAction);
          toast(`Đã gửi lệnh ${actBtn.dataset.devAction}`, "success");
          loadMyDevices();
        } catch (err) {
          toast(err.message, "error");
        }
      }
    });

    // Stream toolbar
    $("stream-back-btn").addEventListener("click", () => switchPage("my-devices"));
    $("stream-close-btn").addEventListener("click", () => switchPage("my-devices"));
    $("stream-controls").addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-action]");
      if (btn && state.streamClient) state.streamClient.sendAction(btn.dataset.action);
    });
    $("stream-text-form").addEventListener("submit", (ev) => {
      ev.preventDefault();
      const input = $("stream-text-input");
      if (state.streamClient && input.value) {
        state.streamClient.sendText(input.value);
        input.value = "";
      }
    });

    // Admin tabs
    $("admin-tabs").addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-tab]");
      if (btn) switchAdminTab(btn.dataset.tab);
    });

    // Admin forms
    $("form-create-user").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        await api.createUser({
          username: String(fd.get("username")).trim(),
          display_name: String(fd.get("display_name") || "").trim() || null,
          password: String(fd.get("password")),
          role: String(fd.get("role")),
        });
        ev.target.reset();
        toast("Đã tạo người dùng", "success");
        renderUsers();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("tbody-users").addEventListener("click", async (ev) => {
      const btn = ev.target.closest("[data-user-toggle]");
      if (!btn) return;
      try {
        await api.patchUser(btn.dataset.userToggle, { status: btn.dataset.nextStatus });
        toast("Đã cập nhật trạng thái user", "success");
        renderUsers();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("form-create-device").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const count = Number(fd.get("count") || 1);
      const profileId = String(fd.get("profile_id") || "");
      const workerId = String(fd.get("worker_id") || "") || null;
      const start = fd.get("start") === "on";
      const name = String(fd.get("name") || "").trim();
      try {
        if (count > 1) {
          await api.bulkCreateDevices({ profile_id: profileId, count, name_prefix: name, worker_id: workerId, start });
          toast(`Đã tạo hàng loạt ${count} máy ảo`, "success");
        } else {
          await api.createDevice({ name, profile_id: profileId, worker_id: workerId, start });
          toast("Đã tạo máy ảo", "success");
        }
        ev.target.reset();
        renderDevicesAdmin();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("tbody-devices").addEventListener("click", async (ev) => {
      const actBtn = ev.target.closest("[data-dev-action]");
      if (actBtn) {
        try {
          await api.deviceAction(actBtn.dataset.devId, actBtn.dataset.devAction);
          toast(`Đã gửi lệnh ${actBtn.dataset.devAction}`, "success");
          renderDevicesAdmin();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }
      const delBtn = ev.target.closest("[data-dev-delete]");
      if (delBtn) {
        const expected = delBtn.dataset.devName;
        const typed = global.prompt(`Nhập chính xác tên máy "${expected}" để xác nhận xóa:`);
        if (typed !== expected) return;
        try {
          await api.deleteDevice(delBtn.dataset.devDelete, typed);
          toast("Đã xếp hàng xóa máy", "success");
          renderDevicesAdmin();
        } catch (err) {
          toast(err.message, "error");
        }
      }
    });

    $("form-create-profile").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      let spec;
      try {
        spec = JSON.parse(String(fd.get("spec") || "{}"));
      } catch (_err) {
        toast("Spec JSON không hợp lệ", "error");
        return;
      }
      try {
        await api.createProfile({
          name: String(fd.get("name")).trim(),
          android_version: String(fd.get("android_version")).trim(),
          spec,
        });
        toast("Đã tạo profile", "success");
        renderProfiles();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("tbody-profiles").addEventListener("click", async (ev) => {
      const btn = ev.target.closest("[data-profile-archive]");
      if (!btn) return;
      try {
        await api.archiveProfile(btn.dataset.profileArchive);
        toast("Đã lưu trữ profile", "success");
        renderProfiles();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("assign-select-all").addEventListener("click", () => {
      $("assign-device-picker").querySelectorAll("input[type=checkbox]").forEach((c) => { c.checked = true; });
    });
    $("assign-clear-all").addEventListener("click", () => {
      $("assign-device-picker").querySelectorAll("input[type=checkbox]").forEach((c) => { c.checked = false; });
    });

    $("form-assign-bulk").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const userId = $("assign-user-select").value;
      const deviceIds = Array.from(
        $("assign-device-picker").querySelectorAll("input[name=assign_device]:checked")
      ).map((c) => c.value);
      const perms = Array.from(
        ev.target.querySelectorAll("input[name=perm]:checked")
      ).map((c) => c.value);
      if (!userId || !deviceIds.length) {
        toast("Chọn người dùng và ít nhất 1 máy ảo", "error");
        return;
      }
      try {
        await api.assignDevices({ user_id: userId, device_ids: deviceIds, perms });
        toast(`Đã gán ${deviceIds.length} máy`, "success");
        renderAssignments();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("tbody-assignments").addEventListener("click", async (ev) => {
      const revokeBtn = ev.target.closest("[data-assign-revoke]");
      if (revokeBtn) {
        try {
          await api.revokeAssignment(revokeBtn.dataset.assignRevoke);
          toast("Đã thu hồi quyền", "success");
          renderAssignments();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }
      const viewOnlyBtn = ev.target.closest("[data-assign-viewonly]");
      if (viewOnlyBtn) {
        try {
          await api.patchAssignment(viewOnlyBtn.dataset.assignViewonly, ["view"]);
          toast("Đã hạ quyền xuống chỉ xem (view)", "success");
          renderAssignments();
        } catch (err) {
          toast(err.message, "error");
        }
      }
    });

    $("form-create-worker").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        const res = await api.createWorker({
          name: String(fd.get("name")).trim(),
          address: String(fd.get("address") || "").trim() || null,
          backend: String(fd.get("backend")),
          capacity_slots: Number(fd.get("capacity_slots") || 10),
        });
        const box = $("worker-token-box");
        box.textContent = `Worker "${res.worker.name}" đã tạo. Agent token (CHỈ HIỆN 1 LẦN, lưu vào deploy/worker.env): ${res.agent_token}`;
        box.classList.remove("hidden");
        ev.target.reset();
        toast("Đã đăng ký worker", "success");
        renderWorkers();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("tbody-workers").addEventListener("click", async (ev) => {
      const btn = ev.target.closest("[data-worker-drain]");
      if (!btn) return;
      try {
        await api.drainWorker(btn.dataset.workerDrain);
        toast("Đã chuyển worker sang draining", "success");
        renderWorkers();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("form-audit-filter").addEventListener("submit", (ev) => {
      ev.preventDefault();
      renderAudit();
    });
  }

  async function boot() {
    wireEvents();
    if (!api.token) {
      showLogin();
      return;
    }
    try {
      state.me = await api.me();
      showApp();
    } catch (_err) {
      api.setToken("");
      showLogin();
    }
  }

  boot();
})(window);
