#!/usr/bin/env bash
# Idempotent Ubuntu 24.04 ARM64 setup script for Cloud Phone Redroid worker node.
# Usage:
#   sudo bash worker/redroid_prep.sh                  # Prepare kernel modules, Docker, sysctl, dirs
#   sudo bash worker/redroid_prep.sh --install-systemd /opt/cloud-phone
#   sudo bash worker/redroid_prep.sh --test-two       # Launch 2 test Redroid containers & verify props

set -euo pipefail

REDROID_IMAGE="${REDROID_IMAGE:-redroid/redroid:13.0.0_64only-arm64}"
CLOUDPHONE_ROOT="${CLOUDPHONE_ROOT:-/srv/cloudphone}"
ACTION="${1:-setup}"
REPO_DIR="${2:-/opt/cloud-phone}"

log()  { printf '[redroid-prep] %s\n' "$*"; }
warn() { printf '[redroid-prep][WARN] %s\n' "$*" >&2; }
die()  { printf '[redroid-prep][ERROR] %s\n' "$*" >&2; exit 1; }

require_root() {
    if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
        die "Please run as root (sudo bash $0)"
    fi
}

check_host() {
    local arch kernel
    arch="$(uname -m)"
    kernel="$(uname -r)"
    log "Host arch=${arch}, kernel=${kernel}"
    if [[ "${arch}" != "aarch64" && "${arch}" != "arm64" ]]; then
        warn "Expected ARM64 (aarch64) for native Redroid ARM64; detected ${arch}."
    fi
}

setup_binder() {
    local krel
    krel="$(uname -r)"
    log "Ensuring linux-modules-extra-${krel} and binder_linux..."

    if ! modinfo binder_linux >/dev/null 2>&1; then
        apt-get update -y
        apt-get install -y "linux-modules-extra-${krel}" || \
            die "Could not install linux-modules-extra-${krel}. Ensure kernel supports binder_linux."
    fi

    cat >/etc/modules-load.d/redroid.conf <<'EOF'
binder_linux
EOF
    cat >/etc/modprobe.d/redroid.conf <<'EOF'
options binder_linux devices=binder,hwbinder,vndbinder
EOF

    if ! lsmod | grep -q '^binder_linux'; then
        modprobe binder_linux devices="binder,hwbinder,vndbinder" || \
            die "Failed to load binder_linux kernel module"
    fi

    mkdir -p /dev/binderfs
    if ! mountpoint -q /dev/binderfs; then
        mount -t binder binder /dev/binderfs || \
            warn "binderfs mount failed (legacy /dev/binder may still be active)"
    fi

    if [[ -e /dev/binderfs/binder-control || -e /dev/binder ]]; then
        log "Binder check OK (/dev/binderfs or /dev/binder present)"
    else
        die "Neither /dev/binderfs/binder-control nor /dev/binder exists after modprobe"
    fi
}

setup_sysctl() {
    log "Applying sysctl tuning (/etc/sysctl.d/99-cloudphone.conf)..."
    cat >/etc/sysctl.d/99-cloudphone.conf <<'EOF'
fs.inotify.max_user_instances = 1024
fs.inotify.max_user_watches = 524288
vm.max_map_count = 262144
net.ipv4.ip_forward = 1
EOF
    sysctl --system >/dev/null
}

install_packages_and_docker() {
    log "Installing base tools (adb, zstd, python3-venv, curl, ca-certificates)..."
    apt-get update -y
    apt-get install -y --no-install-recommends \
        ca-certificates curl gnupg lsb-release \
        android-tools-adb zstd tar python3 python3-venv python3-pip jq

    if ! command -v docker >/dev/null 2>&1; then
        log "Installing Docker Engine..."
        install -m 0755 -d /etc/apt/keyrings
        curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
        chmod a+r /etc/apt/keyrings/docker.asc
        # shellcheck disable=SC1091
        source /etc/os-release
        echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
            >/etc/apt/sources.list.d/docker.list
        apt-get update -y
        apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
    else
        log "Docker already installed: $(docker --version)"
    fi

    # Configure log rotation and disable inter-container traffic on default bridge if no daemon.json exists.
    if [[ ! -f /etc/docker/daemon.json ]]; then
        cat >/etc/docker/daemon.json <<'EOF'
{
  "icc": false,
  "log-driver": "json-file",
  "log-opts": {
    "max-size": "20m",
    "max-file": "3"
  }
}
EOF
        systemctl restart docker
    fi
    systemctl enable --now docker
}

setup_directories() {
    log "Creating Cloud Phone worker directories under ${CLOUDPHONE_ROOT}..."
    mkdir -p "${CLOUDPHONE_ROOT}/instances" "${CLOUDPHONE_ROOT}/snapshots" "${CLOUDPHONE_ROOT}/proxy"
    mkdir -p /etc/cloudphone
    chmod 750 /etc/cloudphone
}

install_systemd_unit() {
    local src_unit="${REPO_DIR}/worker/worker-agent.service"
    [[ -f "${src_unit}" ]] || die "Systemd unit not found at ${src_unit}"

    if [[ ! -d "${REPO_DIR}/.venv" ]]; then
        log "Creating Python virtualenv at ${REPO_DIR}/.venv..."
        python3 -m venv "${REPO_DIR}/.venv"
        "${REPO_DIR}/.venv/bin/pip" install --upgrade pip
        "${REPO_DIR}/.venv/bin/pip" install -r "${REPO_DIR}/worker/requirements.txt"
    fi

    if [[ ! -f /etc/cloudphone/worker.env ]]; then
        cp "${REPO_DIR}/deploy/worker.env.example" /etc/cloudphone/worker.env
        chmod 600 /etc/cloudphone/worker.env
        warn "Created /etc/cloudphone/worker.env from example — edit WORKER_TOKEN and CONTROLPLANE_URL before starting."
    fi

    cp "${src_unit}" /etc/systemd/system/worker-agent.service
    systemctl daemon-reload
    systemctl enable worker-agent.service
    log "Installed worker-agent.service. Start with: systemctl start worker-agent"
}

run_two_container_test() {
    log "Pulling ${REDROID_IMAGE}..."
    docker pull "${REDROID_IMAGE}"

    mkdir -p "${CLOUDPHONE_ROOT}/instances/test-a54/data" "${CLOUDPHONE_ROOT}/instances/test-pixel8/data"
    docker rm -f redroid-test-a54 redroid-test-pixel8 >/dev/null 2>&1 || true

    log "Starting Container 1: Samsung Galaxy A54 (127.0.0.1:5555)..."
    docker run -d --name redroid-test-a54 --privileged \
        --memory 2048m --cpus 2 \
        -v "${CLOUDPHONE_ROOT}/instances/test-a54/data:/data" \
        -p 127.0.0.1:5555:5555 \
        "${REDROID_IMAGE}" \
        androidboot.redroid_width=1080 androidboot.redroid_height=2340 \
        androidboot.redroid_dpi=450 androidboot.redroid_fps=30 \
        androidboot.redroid_gpu_mode=guest androidboot.use_memfd=true \
        ro.product.brand=samsung ro.product.manufacturer=samsung \
        ro.product.model=SM-A546B ro.product.device=a54x \
        ro.product.name=a54xnaxx ro.serialno=RLABA540001

    log "Starting Container 2: Google Pixel 8 (127.0.0.1:5556)..."
    docker run -d --name redroid-test-pixel8 --privileged \
        --memory 2048m --cpus 2 \
        -v "${CLOUDPHONE_ROOT}/instances/test-pixel8/data:/data" \
        -p 127.0.0.1:5556:5555 \
        "${REDROID_IMAGE}" \
        androidboot.redroid_width=1080 androidboot.redroid_height=2400 \
        androidboot.redroid_dpi=420 androidboot.redroid_fps=30 \
        androidboot.redroid_gpu_mode=guest androidboot.use_memfd=true \
        ro.product.brand=google ro.product.manufacturer=Google \
        ro.product.model="Pixel 8" ro.product.device=shiba \
        ro.product.name=shiba ro.serialno=LABSHIBA0002

    log "Waiting 20s for Android boot..."
    sleep 20

    for port in 5555 5556; do
        adb connect "127.0.0.1:${port}" || true
        printf '\n--- Device 127.0.0.1:%s ---\n' "${port}"
        adb -s "127.0.0.1:${port}" shell getprop ro.product.brand
        adb -s "127.0.0.1:${port}" shell getprop ro.product.model
        adb -s "127.0.0.1:${port}" shell getprop ro.product.device
        adb -s "127.0.0.1:${port}" shell getprop ro.serialno
        adb -s "127.0.0.1:${port}" shell wm size
    done
}

main() {
    require_root
    check_host
    case "${ACTION}" in
        setup)
            setup_binder
            setup_sysctl
            install_packages_and_docker
            setup_directories
            log "Worker host preparation complete."
            ;;
        --install-systemd)
            setup_directories
            install_systemd_unit
            ;;
        --test-two)
            run_two_container_test
            ;;
        *)
            die "Unknown option: ${ACTION}. Use: setup | --install-systemd [repo_dir] | --test-two"
            ;;
    esac
}

main "$@"
