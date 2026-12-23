/* Control Plane REST API client matching server/controlplane endpoints. */
(function (global) {
  "use strict";

  const STORAGE_TOKEN = "cp_access_token";
  const STORAGE_API_BASE = "cp_api_base";
  const STORAGE_GW_BASE = "cp_gw_base";

  function trimSlash(url) {
    return String(url || "").trim().replace(/\/+$/, "");
  }

  class CloudPhoneAPI {
    constructor() {
      this.token = sessionStorage.getItem(STORAGE_TOKEN) || "";
      this.apiBase = trimSlash(localStorage.getItem(STORAGE_API_BASE) || "");
      this.gatewayBase = trimSlash(localStorage.getItem(STORAGE_GW_BASE) || "");
    }

    setEndpoints(apiBase, gatewayBase) {
      this.apiBase = trimSlash(apiBase);
      this.gatewayBase = trimSlash(gatewayBase);
      if (this.apiBase) localStorage.setItem(STORAGE_API_BASE, this.apiBase);
      else localStorage.removeItem(STORAGE_API_BASE);
      if (this.gatewayBase) localStorage.setItem(STORAGE_GW_BASE, this.gatewayBase);
      else localStorage.removeItem(STORAGE_GW_BASE);
    }

    setToken(token) {
      this.token = token || "";
      if (this.token) sessionStorage.setItem(STORAGE_TOKEN, this.token);
      else sessionStorage.removeItem(STORAGE_TOKEN);
    }

    buildWsUrl(gatewayPath) {
      const base = this.gatewayBase || global.location.origin;
      const wsBase = base.replace(/^https:/i, "wss:").replace(/^http:/i, "ws:");
      const path = gatewayPath.startsWith("/") ? gatewayPath : "/" + gatewayPath;
      return wsBase + path;
    }

    async request(method, path, body) {
      const headers = { Accept: "application/json" };
      if (this.token) headers.Authorization = "Bearer " + this.token;
      const init = { method, headers };
      if (body !== undefined) {
        headers["Content-Type"] = "application/json";
        init.body = JSON.stringify(body);
      }
      const resp = await fetch(this.apiBase + path, init);
      const text = await resp.text();
      let data = null;
      try {
        data = text ? JSON.parse(text) : null;
      } catch (_err) {
        data = { detail: text };
      }
      if (!resp.ok) {
        const msg = (data && (data.detail || data.message)) || ("HTTP " + resp.status);
        const err = new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
        err.status = resp.status;
        throw err;
      }
      return data;
    }

    // Auth & self
    async login(username, password) {
      const res = await this.request("POST", "/api/auth/login", { username, password });
      this.setToken(res.access_token);
      return res;
    }

    async logout() {
      try {
        if (this.token) await this.request("POST", "/api/auth/logout");
      } finally {
        this.setToken("");
      }
    }

    me() { return this.request("GET", "/api/me"); }
    myDevices() { return this.request("GET", "/api/me/devices"); }
    mySessions() { return this.request("GET", "/api/me/sessions"); }

    // Devices & sessions
    capacity() { return this.request("GET", "/api/capacity"); }
    listDevices() { return this.request("GET", "/api/devices"); }
    createDevice(payload) { return this.request("POST", "/api/devices", payload); }
    bulkCreateDevices(payload) { return this.request("POST", "/api/devices/bulk", payload); }
    deviceAction(deviceId, action) { return this.request("POST", `/api/devices/${deviceId}/${action}`); }
    deleteDevice(deviceId, confirmName) {
      const q = new URLSearchParams({ confirm: confirmName });
      return this.request("DELETE", `/api/devices/${deviceId}?${q.toString()}`);
    }
    openSession(deviceId, mode) {
      return this.request("POST", `/api/devices/${deviceId}/session`, { mode });
    }
    closeSession(sessionId) { return this.request("DELETE", `/api/sessions/${sessionId}`); }

    // Users
    listUsers() { return this.request("GET", "/api/users"); }
    createUser(payload) { return this.request("POST", "/api/users", payload); }
    patchUser(userId, payload) { return this.request("PATCH", `/api/users/${userId}`, payload); }

    // Profiles
    listProfiles() { return this.request("GET", "/api/profiles"); }
    createProfile(payload) { return this.request("POST", "/api/profiles", payload); }
    archiveProfile(profileId) { return this.request("DELETE", `/api/profiles/${profileId}`); }

    // Assignments
    listAssignments() { return this.request("GET", "/api/assignments"); }
    assignDevices(payload) { return this.request("POST", "/api/assignments", payload); }
    patchAssignment(assignmentId, perms) {
      return this.request("PATCH", `/api/assignments/${assignmentId}`, { perms });
    }
    revokeAssignment(assignmentId) { return this.request("DELETE", `/api/assignments/${assignmentId}`); }

    // Workers
    listWorkers() { return this.request("GET", "/api/workers"); }
    createWorker(payload) { return this.request("POST", "/api/workers", payload); }
    drainWorker(workerId) { return this.request("POST", `/api/workers/${workerId}/drain`); }

    // Audit
    listAudit(params) {
      const q = new URLSearchParams();
      if (params && params.action) q.set("action", params.action);
      if (params && params.result) q.set("result", params.result);
      if (params && params.limit) q.set("limit", String(params.limit));
      const qs = q.toString();
      return this.request("GET", "/api/audit" + (qs ? "?" + qs : ""));
    }
  }

  global.CloudPhoneAPI = CloudPhoneAPI;
})(window);
