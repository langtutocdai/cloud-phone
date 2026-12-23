/* WebSocket stream viewer + interactive touch/key controller for /stream/{worker}/ws. */
(function (global) {
  "use strict";

  class StreamClient {
    constructor(canvas, opts) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.onLog = opts.onLog || function () {};
      this.onStatus = opts.onStatus || function () {};
      this.onStats = opts.onStats || function () {};
      this.onReady = opts.onReady || function () {};

      this.ws = null;
      this.canControl = false;
      this.deviceName = "";
      this.backend = "stub";
      this.videoWidth = 720;
      this.videoHeight = 1280;
      this.frames = 0;
      this.bytes = 0;
      this.ripples = [];
      this.pointerDown = false;
      this.pingTimer = null;
      this._boundHandlers = [];
      this._bindCanvas();
    }

    _bindCanvas() {
      const getCoords = (ev) => {
        const rect = this.canvas.getBoundingClientRect();
        const x = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
        const y = Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height));
        return { x: Number(x.toFixed(4)), y: Number(y.toFixed(4)) };
      };

      const onDown = (ev) => {
        if (!this.canControl) {
          this.onLog("Bị chặn: phiên chỉ xem (view-only)");
          return;
        }
        this.pointerDown = true;
        const pos = getCoords(ev);
        this.ripples.push({ x: pos.x, y: pos.y, t: Date.now() });
        this.sendJson({ type: "touch", action: "down", x: pos.x, y: pos.y });
        this._drawPlaceholder();
      };

      const onMove = (ev) => {
        if (!this.pointerDown || !this.canControl) return;
        const pos = getCoords(ev);
        this.sendJson({ type: "touch", action: "move", x: pos.x, y: pos.y });
      };

      const onUp = (ev) => {
        if (!this.pointerDown) return;
        this.pointerDown = false;
        const pos = getCoords(ev);
        this.sendJson({ type: "touch", action: "up", x: pos.x, y: pos.y });
      };

      const listeners = [
        ["pointerdown", onDown],
        ["pointermove", onMove],
        ["pointerup", onUp],
        ["pointercancel", onUp],
      ];
      for (const [name, fn] of listeners) {
        this.canvas.addEventListener(name, fn);
        this._boundHandlers.push([name, fn]);
      }
    }

    connect(wsUrl, streamToken, deviceName) {
      this.disconnect();
      this.deviceName = deviceName || "Android";
      this.frames = 0;
      this.bytes = 0;
      this.onStatus("connecting", "Đang kết nối...");
      this.onLog("Mở WSS tới " + wsUrl);
      this._drawPlaceholder("Đang xác thực stream token...");

      const ws = new WebSocket(wsUrl);
      ws.binaryType = "arraybuffer";
      this.ws = ws;

      ws.onopen = () => {
        // Send stream token in first WS frame (never in URL)
        ws.send(JSON.stringify({ type: "auth", token: streamToken }));
        this.onLog("Đã gửi auth frame (token ẩn)");
      };

      ws.onmessage = (ev) => {
        if (typeof ev.data === "string") {
          this._handleJson(ev.data);
        } else if (ev.data instanceof ArrayBuffer) {
          this.frames += 1;
          this.bytes += ev.data.byteLength;
          this.onStats(this.frames, this.bytes);
          this._drawPlaceholder();
        }
      };

      ws.onerror = () => {
        this.onLog("Lỗi WebSocket (kiểm tra gateway đang chạy)");
      };

      ws.onclose = (ev) => {
        this._stopPing();
        const reason = ev.reason || ("code=" + ev.code);
        this.onStatus("closed", "Đã ngắt (" + reason + ")");
        this.onLog("Đóng kết nối: " + reason);
        this._drawPlaceholder("Phiên đã đóng: " + reason);
      };
    }

    _handleJson(raw) {
      let msg;
      try {
        msg = JSON.parse(raw);
      } catch (_err) {
        return;
      }
      if (msg.type === "ready") {
        this.canControl = Boolean(msg.can_control);
        this.backend = msg.backend || "stub";
        this.canvas.classList.toggle("readonly", !this.canControl);
        this.onStatus("connected", this.canControl ? "Đang điều khiển" : "Chỉ xem (View-only)");
        this.onLog(`Sẵn sàng · backend=${this.backend} · perms=[${(msg.perms || []).join(",")}]`);
        this.onReady(msg);
        this._startPing();
        this._drawPlaceholder();
      } else if (msg.type === "video_meta") {
        this.videoWidth = msg.width || 720;
        this.videoHeight = msg.height || 1280;
        this.backend = msg.backend || this.backend;
        this.onLog(`Video ${msg.codec || "h264"} ${this.videoWidth}x${this.videoHeight}`);
        this._drawPlaceholder();
      } else if (msg.type === "error") {
        this.onLog(`Lỗi gateway [${msg.code}]: ${msg.detail}`);
      } else if (msg.type === "closed") {
        this.onLog(`Gateway kết thúc phiên: ${msg.reason}`);
      }
    }

    _startPing() {
      this._stopPing();
      this.pingTimer = setInterval(() => {
        this.sendJson({ type: "ping", ts: Date.now() });
      }, 15000);
    }

    _stopPing() {
      if (this.pingTimer) {
        clearInterval(this.pingTimer);
        this.pingTimer = null;
      }
    }

    sendJson(obj) {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify(obj));
        return true;
      }
      return false;
    }

    sendAction(name) {
      if (!this.canControl) {
        this.onLog("Bị chặn: phiên chỉ xem (view-only)");
        return false;
      }
      this.onLog("Gửi phím: " + name);
      return this.sendJson({ type: "action", name });
    }

    sendText(text) {
      if (!this.canControl || !text) return false;
      this.onLog("Gửi văn bản (" + text.length + " ký tự)");
      return this.sendJson({ type: "text", text });
    }

    _drawPlaceholder(statusText) {
      const ctx = this.ctx;
      const w = this.canvas.width;
      const h = this.canvas.height;
      ctx.fillStyle = "#0b1016";
      ctx.fillRect(0, 0, w, h);

      // Subtle screen grid
      ctx.strokeStyle = "rgba(148, 163, 184, 0.08)";
      ctx.lineWidth = 1;
      for (let x = 36; x < w; x += 36) {
        ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
      }
      for (let y = 36; y < h; y += 36) {
        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
      }

      // Header bar
      ctx.fillStyle = "#16202b";
      ctx.fillRect(0, 0, w, 40);
      ctx.fillStyle = "#e7edf4";
      ctx.font = "600 13px system-ui, sans-serif";
      ctx.fillText(this.deviceName || "Cloud Phone", 14, 25);
      ctx.fillStyle = this.canControl ? "#4ade80" : "#fbbf24";
      ctx.font = "600 11px ui-monospace, monospace";
      ctx.fillText(this.canControl ? "CONTROL" : "VIEW ONLY", w - 90, 24);

      // Center info
      ctx.fillStyle = "#94a3b8";
      ctx.font = "600 14px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(statusText || `Stream H.264 (${this.backend})`, w / 2, h / 2 - 22);
      ctx.font = "12px ui-monospace, monospace";
      ctx.fillStyle = "#64748b";
      ctx.fillText(`${this.videoWidth}x${this.videoHeight} · ${this.frames} frames · ${(this.bytes / 1024).toFixed(1)} KB`, w / 2, h / 2 + 4);
      if (this.backend === "stub") {
        ctx.fillText("Chế độ stub: chạm lên màn hình để test control", w / 2, h / 2 + 28);
      }
      ctx.textAlign = "left";

      // Render recent touch ripples
      const now = Date.now();
      this.ripples = this.ripples.filter((r) => now - r.t < 900);
      for (const r of this.ripples) {
        const age = (now - r.t) / 900;
        ctx.strokeStyle = `rgba(59, 130, 246, ${(1 - age).toFixed(2)})`;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(r.x * w, r.y * h, 8 + age * 22, 0, Math.PI * 2);
        ctx.stroke();
      }
    }

    disconnect() {
      this._stopPing();
      if (this.ws) {
        try {
          if (this.ws.readyState === WebSocket.OPEN) {
            this.ws.send(JSON.stringify({ type: "close" }));
          }
          this.ws.close();
        } catch (_err) {
          // ignore
        }
        this.ws = null;
      }
    }

    destroy() {
      this.disconnect();
      for (const [name, fn] of this._boundHandlers) {
        this.canvas.removeEventListener(name, fn);
      }
      this._boundHandlers = [];
    }
  }

  global.StreamClient = StreamClient;
})(window);
