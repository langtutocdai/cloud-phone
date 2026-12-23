# Cloud Phone Worker (Redroid ARM64 + Proxy Sidecar + CLI)

Module worker chạy trên node **Linux ARM64 (Ubuntu 24.04 LTS)** để quản lý vòng đời container Android Redroid, cô lập mạng qua proxy sidecar nối `smartproxy_app`, và kết nối **outbound-only** về Control Plane.

## 1. Yêu cầu hạ tầng VPS ARM64

| Quy mô | Cấu hình tối thiểu | Gợi ý VPS |
|---|---|---|
| PoC (2 máy) | 4 vCPU ARM64, 8 GB RAM, 80 GB NVMe | Hetzner CAX21 |
| 4 máy song song | 8 vCPU ARM64, 16 GB RAM, 160 GB NVMe | Hetzner CAX31 |
| 8 máy song song | 16 vCPU ARM64, 32 GB RAM, 320 GB NVMe | Hetzner CAX41 |

Yêu cầu hệ điều hành:
- **Ubuntu 24.04 LTS ARM64 (`aarch64`)** (không cần `/dev/kvm`, chỉ cần module kernel `binder_linux`).
- Docker Engine ≥ 24, `android-tools-adb`, `zstd`, Python ≥ 3.11.
- Firewall chỉ mở SSH (và WireGuard/Tailscale nếu nối Control Plane) — **tuyệt đối không mở cổng ADB (5555+) ra Internet**.

## 2. Chuẩn bị host trên VPS ARM64

```bash
git clone <repo-url> /opt/cloud-phone
cd /opt/cloud-phone
sudo bash worker/redroid_prep.sh
```

Script `worker/redroid_prep.sh` chạy idempotent, tự động:
1. Cài `linux-modules-extra-$(uname -r)`, nạp `binder_linux` (`devices=binder,hwbinder,vndbinder`) và mount `/dev/binderfs`.
2. Tinh chỉnh `sysctl` (`fs.inotify.*`, `vm.max_map_count`, `net.ipv4.ip_forward=1`).
3. Cài Docker Engine + `adb` + `zstd` + cấu hình `/etc/docker/daemon.json` (`icc: false`, log rotation).
4. Tạo thư mục `/srv/cloudphone/{instances,snapshots,proxy}`.

## 3. Chạy Worker Agent

### Cách A — systemd (khuyến nghị trên VPS)
```bash
sudo bash worker/redroid_prep.sh --install-systemd /opt/cloud-phone
sudo nano /etc/cloudphone/worker.env   # Điền CONTROLPLANE_URL & WORKER_TOKEN
sudo systemctl start worker-agent
sudo journalctl -u worker-agent -f
```

### Cách B — Docker Compose
```bash
cp deploy/worker.env.example deploy/worker.env
chmod 600 deploy/worker.env
nano deploy/worker.env
docker compose -f deploy/docker-compose.worker.yml up -d --build
docker compose -f deploy/docker-compose.worker.yml logs -f
```

### Giao thức kết nối Control Plane (`worker/agent.py`)
- **Outbound WSS** (legacy, chỉ khi đặt `CONTROLPLANE_TRANSPORT=ws`; Control Plane hiện CHƯA có endpoint `/agent/ws`): gửi `Authorization: Bearer <WORKER_TOKEN>`, tự đăng ký node (`register`), gửi `heartbeat` định kỳ kèm CPU/RAM/disk + danh sách container thực tế, nhận `job` (`device.create|start|stop|restart|reset|delete|snapshot|restore|logs|list`, `proxy.healthcheck`), trả `job_result` kèm log & thời gian chạy; tự reconnect với exponential backoff.
- **HTTP polling (mặc định, khớp `server/controlplane/api_agent.py`)**: bearer = agent token từ `POST /api/workers`; gọi `POST /agent/register`, `POST /agent/heartbeat` (state docker được map về `stopped|starting|running|stopping|error`, bỏ container không phải UUID), `POST /agent/jobs/claim`, `POST /agent/jobs/{id}/report`. Job type CP gửi: `device.create|start|stop|reboot|reset|suspend|snapshot|restore|delete` (`restart` là alias của `reboot`).

## 4. Test nhanh 2 container Redroid ARM64 với 2 profile khác nhau

Có thể chạy tự động bằng script:
```bash
sudo bash worker/redroid_prep.sh --test-two
```

Hoặc chạy bằng tay từng bước (chỉ bind `127.0.0.1`, không public):

```bash
# Container 1: Samsung Galaxy A54 (127.0.0.1:5555)
mkdir -p /srv/cloudphone/instances/test-a54/data
docker run -d --name redroid-test-a54 --privileged \
  --memory 2048m --cpus 2 \
  -v /srv/cloudphone/instances/test-a54/data:/data \
  -p 127.0.0.1:5555:5555 \
  redroid/redroid:13.0.0_64only-arm64 \
  androidboot.redroid_width=1080 androidboot.redroid_height=2340 \
  androidboot.redroid_dpi=450 androidboot.redroid_fps=30 \
  androidboot.redroid_gpu_mode=guest androidboot.use_memfd=true \
  ro.product.brand=samsung ro.product.manufacturer=samsung \
  ro.product.model=SM-A546B ro.product.device=a54x ro.serialno=RLABA540001

# Container 2: Google Pixel 8 (127.0.0.1:5556)
mkdir -p /srv/cloudphone/instances/test-pixel8/data
docker run -d --name redroid-test-pixel8 --privileged \
  --memory 2048m --cpus 2 \
  -v /srv/cloudphone/instances/test-pixel8/data:/data \
  -p 127.0.0.1:5556:5555 \
  redroid/redroid:13.0.0_64only-arm64 \
  androidboot.redroid_width=1080 androidboot.redroid_height=2400 \
  androidboot.redroid_dpi=420 androidboot.redroid_fps=30 \
  androidboot.redroid_gpu_mode=guest androidboot.use_memfd=true \
  ro.product.brand=google ro.product.manufacturer=Google \
  ro.product.model="Pixel 8" ro.product.device=shiba ro.serialno=LABSHIBA0002
```

Kiểm tra `getprop` của 2 máy:
```bash
adb connect 127.0.0.1:5555
adb connect 127.0.0.1:5556

adb -s 127.0.0.1:5555 shell "getprop ro.product.model; getprop ro.product.device; getprop ro.serialno; wm size"
# Kỳ vọng: SM-A546B / a54x / RLABA540001 / Physical size: 1080x2340

adb -s 127.0.0.1:5556 shell "getprop ro.product.model; getprop ro.product.device; getprop ro.serialno; wm size"
# Kỳ vọng: Pixel 8 / shiba / LABSHIBA0002 / Physical size: 1080x2400
```

## 5. Proxy Sidecar nối `smartproxy_app` (`worker/proxy.py`)

Mỗi máy ảo có thể ghép 1-1 với container `cp-proxy-<device_id>` (chạy `metacubex/mihomo` chế độ TUN):
- Redroid chạy với `--network container:cp-proxy-<device_id>`, cổng ADB `127.0.0.1:<port>:5555` chỉ mở trên sidecar.
- **Chống DNS leak**: bật `fake-ip` + `dns-hijack` + DoH đi qua `UPSTREAM`.
- **Chống LAN/host leak**: chặn toàn bộ RFC1918 (`10/8`, `172.16/12`, `192.168/16`), CGNAT (`100.64/10`), cloud metadata (`169.254/16`), và tắt IPv6 trong namespace sidecar.
- Cấu hình upstream qua tham số `--proxy` hoặc biến môi trường `SMARTPROXY_API_URL` + `SMARTPROXY_API_KEY` (hoặc `SMARTPROXY_DEFAULT_UPSTREAM`).

## 6. Sử dụng CLI (`tools/emu.py`)

### Chế độ standalone `--local` (chạy trực tiếp trên VPS worker)
```bash
# Dry-run xem lệnh docker và config proxy (chạy được cả trên Windows không cần Docker)
python tools/emu.py --local --dry-run device create dev-01 \
  --profile sample_profile.json --adb-port 5555 \
  --proxy socks5://user:pass@proxy.example.com:1080

# Tạo, liệt kê, snapshot, reset, xóa
python tools/emu.py --local device create dev-01 --profile sample_profile.json --adb-port 5555
python tools/emu.py --local device list
python tools/emu.py --local device snapshot dev-01 clean-v1
python tools/emu.py --local device reset dev-01
python tools/emu.py --local device restore dev-01 clean-v1
python tools/emu.py --local proxy check dev-01
python tools/emu.py --local device delete dev-01
```

### Chế độ Control Plane
```bash
python tools/emu.py login --api-url https://cp.example.com --token "$CLOUDPHONE_TOKEN"
python tools/emu.py device create vn-a54-01 --profile <profile_id>
python tools/emu.py device list
python tools/emu.py device assign vn-a54-01 --user <user_id> --perms view,control
```

## 7. Chạy unit tests (Windows / Linux, không cần Docker)

```bash
pytest tests/worker -v
```
