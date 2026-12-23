#!/usr/bin/env bash
# Phase 0 PoC runner: RedotPay on Redroid ARM64 + GMS + DeviceProfile + optional smartproxy.
# Runs on an Ubuntu 24.04 ARM64 VPS (e.g., Oracle Ampere A1 2 OCPU / 12 GB RAM).
#
# Usage:
#   bash scripts/poc/redotpay_poc.sh [options]
#   bash scripts/poc/redotpay_poc.sh --apk /opt/poc/redotpay.apk --image cloudphone/redroid-gms-realism:14
#   SMARTPROXY_URL="socks5://user:pass@host:port" bash scripts/poc/redotpay_poc.sh --apk /opt/poc/redotpay.apk
#   bash scripts/poc/redotpay_poc.sh --dry-run
set -euo pipefail

# Defaults
APK_PATH="${APK_PATH:-/opt/poc/redotpay.apk}"
REDROID_IMAGE="${REDROID_IMAGE:-cloudphone/redroid-gms-realism:14}"
TEMPLATE_ID="${TEMPLATE_ID:-oppo-a78}"
REGION="${REGION:-vn}"
SEED="${SEED:-poc-redotpay-01}"
INSTANCE_ID="${INSTANCE_ID:-poc-redotpay-1}"
CONTAINER_NAME="${CONTAINER_NAME:-poc-redotpay}"
ADB_PORT="${ADB_PORT:-5555}"
OUT_BASE="${OUT_BASE:-/opt/poc}"
MEM_LIMIT="${MEM_LIMIT:-4096m}"
CPU_LIMIT="${CPU_LIMIT:-2}"
BOOT_TIMEOUT="${BOOT_TIMEOUT:-120}"
LAUNCH_RUNS="${LAUNCH_RUNS:-3}"
LAUNCH_WAIT="${LAUNCH_WAIT:-10}"
REDOTPAY_PKG="${REDOTPAY_PKG:-com.redotpay}"
PROXY_URL="${SMARTPROXY_URL:-}"
SPIC_APK_PATH="${SPIC_APK_PATH:-}"
SKIP_SPIC="0"
DRY_RUN="0"
CLEANUP_ON_EXIT="0"

# Verified public Play Integrity Checker: SPIC (Simple Play Integrity Checker) v1.4.0
# Source: https://github.com/herzhenr/spic-android/releases/tag/v1.4.0
SPIC_URL="https://github.com/herzhenr/spic-android/releases/download/v1.4.0/spic-v1.4.0.apk"
SPIC_SHA256="a9b0036ed4b78b486fcd957fc7038d441cd6e896961ffb6b1bccfd7f03b3e471"
SPIC_PKG="com.henrikherzig.playintegritychecker"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"

log()  { printf '[poc][%s] %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
warn() { printf '[poc][%s][WARN] %s\n' "$(date -u +%H:%M:%SZ)" "$*" >&2; }
die()  { printf '[poc][%s][ERROR] %s\n' "$(date -u +%H:%M:%SZ)" "$*" >&2; exit 1; }

usage() {
    cat <<EOF
Usage: bash scripts/poc/redotpay_poc.sh [options]

Options:
  --apk PATH             RedotPay APK path (default: /opt/poc/redotpay.apk)
  --image IMAGE          Redroid GMS Docker image (default: cloudphone/redroid-gms-realism:14)
  --template ID          Device profile template_id (default: oppo-a78, Android 14)
  --region CODE          Profile region (default: vn)
  --seed STR             Deterministic profile seed (default: poc-redotpay-01)
  --container-name NAME  Redroid container name (default: poc-redotpay)
  --adb-port PORT        Localhost ADB port (default: 5555)
  --out-base DIR         Base output directory (default: /opt/poc)
  --proxy-url URL        Upstream smartproxy URL (or set env SMARTPROXY_URL; never printed)
  --package NAME         Override RedotPay Android package name (default: com.redotpay)
  --spic-apk PATH        Use local SPIC APK instead of downloading v1.4.0 from GitHub
  --skip-spic            Skip installing Play Integrity Checker APK
  --cleanup              Stop and remove PoC container/sidecar on exit
  --dry-run              Print planned actions without running Docker/ADB
  -h, --help             Show this help
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --apk)            APK_PATH="$2"; shift 2 ;;
        --image)          REDROID_IMAGE="$2"; shift 2 ;;
        --template)       TEMPLATE_ID="$2"; shift 2 ;;
        --region)         REGION="$2"; shift 2 ;;
        --seed)           SEED="$2"; shift 2 ;;
        --container-name) CONTAINER_NAME="$2"; shift 2 ;;
        --adb-port)       ADB_PORT="$2"; shift 2 ;;
        --out-base)       OUT_BASE="$2"; shift 2 ;;
        --proxy-url)      PROXY_URL="$2"; shift 2 ;;
        --package)        REDOTPAY_PKG="$2"; shift 2 ;;
        --spic-apk)       SPIC_APK_PATH="$2"; shift 2 ;;
        --skip-spic)      SKIP_SPIC="1"; shift ;;
        --cleanup)        CLEANUP_ON_EXIT="1"; shift ;;
        --dry-run)        DRY_RUN="1"; shift ;;
        -h|--help)        usage; exit 0 ;;
        *)                die "Unknown argument: $1 (use --help)" ;;
    esac
done

TIMESTAMP="$(date -u +%Y%m%d-%H%M%S)"
REPORT_DIR="${OUT_BASE}/report-${TIMESTAMP}"
TAR_PATH="${OUT_BASE}/report-${TIMESTAMP}.tar.gz"
DATA_DIR="${OUT_BASE}/data-${CONTAINER_NAME}-${TIMESTAMP}"
ADB_SERIAL="127.0.0.1:${ADB_PORT}"
SIDECAR_NAME=""

cleanup() {
    if [[ "${CLEANUP_ON_EXIT}" == "1" && "${DRY_RUN}" == "0" ]]; then
        log "Cleaning up PoC container ${CONTAINER_NAME}..."
        docker rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true
        if [[ -n "${SIDECAR_NAME}" ]]; then
            docker rm -f "${SIDECAR_NAME}" >/dev/null 2>&1 || true
        fi
    fi
}
trap cleanup EXIT

preflight() {
    log "Preflight checks (arch=$(uname -m), image=${REDROID_IMAGE}, template=${TEMPLATE_ID})"
    if [[ "${DRY_RUN}" == "1" ]]; then
        log "[DRY-RUN] Skipping host kernel/Docker/ADB/APK checks."
        log "[DRY-RUN] Would create report dir: ${REPORT_DIR}"
        log "[DRY-RUN] Would generate profile: ${PYTHON_BIN} -m profiles generate --template ${TEMPLATE_ID} --region ${REGION} --seed ${SEED}"
        log "[DRY-RUN] Would launch container ${CONTAINER_NAME} from ${REDROID_IMAGE} on ${ADB_SERIAL} (mem=${MEM_LIMIT}, cpus=${CPU_LIMIT})"
        if [[ -n "${PROXY_URL}" ]]; then
            log "[DRY-RUN] Would start proxy sidecar via worker.proxy.ProxyManager (credentials redacted)"
        else
            log "[DRY-RUN] No SMARTPROXY_URL/--proxy-url set: direct container networking"
        fi
        log "[DRY-RUN] Would install APK: ${APK_PATH} (pkg=${REDOTPAY_PKG})"
        if [[ "${SKIP_SPIC}" == "0" ]]; then
            log "[DRY-RUN] Would install SPIC from ${SPIC_URL} (sha256=${SPIC_SHA256})"
        fi
        log "[DRY-RUN] Would run ${LAUNCH_RUNS} launch iterations, collect diagnostics, analyze report, and pack ${TAR_PATH}"
        exit 0
    fi

    local arch
    arch="$(uname -m)"
    if [[ "${arch}" != "aarch64" && "${arch}" != "arm64" ]]; then
        warn "Expected ARM64 host (aarch64); detected ${arch}."
    fi

    for cmd in docker adb "${PYTHON_BIN}" curl tar sha256sum; do
        command -v "${cmd}" >/dev/null 2>&1 || die "Missing required command: ${cmd}"
    done

    if [[ ! -e /dev/binderfs/binder-control && ! -e /dev/binder ]]; then
        die "Binder device missing (/dev/binderfs or /dev/binder). Run worker/redroid_prep.sh first."
    fi

    [[ -f "${APK_PATH}" ]] || die "RedotPay APK not found at ${APK_PATH}"

    if ! docker image inspect "${REDROID_IMAGE}" >/dev/null 2>&1; then
        die "Docker image ${REDROID_IMAGE} not found locally. Build it first (see docs/poc_redotpay_plan.md)."
    fi

    mkdir -p "${REPORT_DIR}" "${DATA_DIR}"
    chmod 750 "${REPORT_DIR}"
}

generate_profile() {
    log "Generating device profile (${TEMPLATE_ID}, region=${REGION})..."
    PYTHONPATH="${REPO_ROOT}" "${PYTHON_BIN}" -m profiles generate \
        --template "${TEMPLATE_ID}" \
        --out "${REPORT_DIR}/profile.json" \
        --seed "${SEED}" \
        --instance-id "${INSTANCE_ID}" \
        --region "${REGION}" \
        --registry "${REPORT_DIR}/registry.sqlite" \
        >"${REPORT_DIR}/profile_gen.log"

    PYTHONPATH="${REPO_ROOT}" "${PYTHON_BIN}" -m realism.apply_profile \
        --profile "${REPORT_DIR}/profile.json" \
        --boot-args \
        >"${REPORT_DIR}/boot_args.txt"
}

start_proxy_sidecar_if_needed() {
    if [[ -z "${PROXY_URL}" ]]; then
        warn "No --proxy-url / SMARTPROXY_URL provided; Redroid will use VPS host egress IP."
        return 0
    fi

    log "Starting per-device proxy sidecar via worker.proxy.ProxyManager (credentials redacted)..."
    local wifi_mac
    wifi_mac="$(PYTHONPATH="${REPO_ROOT}" "${PYTHON_BIN}" -c '
import json, sys
p = json.load(open(sys.argv[1], encoding="utf-8"))
print(p.get("identity", {}).get("wifi_mac", ""))
' "${REPORT_DIR}/profile.json")"

    # Pass proxy URL via env to avoid exposing secrets in process argv.
    SIDECAR_NAME="$(
        POC_PROXY_URL="${PROXY_URL}" \
        POC_PROXY_DIR="${OUT_BASE}/proxy-${TIMESTAMP}" \
        POC_DEVICE_ID="${INSTANCE_ID}" \
        POC_ADB_PORT="${ADB_PORT}" \
        POC_WIFI_MAC="${wifi_mac}" \
        POC_BINDING_OUT="${REPORT_DIR}/proxy_binding.json" \
        PYTHONPATH="${REPO_ROOT}" "${PYTHON_BIN}" -c '
import json, os
from worker.proxy import ProxyManager
pm = ProxyManager(proxy_dir=os.environ["POC_PROXY_DIR"])
binding = pm.start_sidecar(
    os.environ["POC_DEVICE_ID"],
    adb_port=int(os.environ["POC_ADB_PORT"]),
    proxy_url=os.environ["POC_PROXY_URL"],
    wifi_mac=os.environ.get("POC_WIFI_MAC") or None,
)
with open(os.environ["POC_BINDING_OUT"], "w", encoding="utf-8") as fh:
    json.dump({
        "sidecar_name": binding.sidecar_name,
        "adb_port": binding.adb_port,
        "upstream_masked": binding.upstream_masked,
        "mode": binding.mode,
    }, fh, indent=2)
print(binding.sidecar_name)
'
    )"
    log "Proxy sidecar started: ${SIDECAR_NAME}"
}

start_redroid_container() {
    log "Starting Redroid container ${CONTAINER_NAME} (${REDROID_IMAGE})..."
    docker rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true

    local -a boot_args=()
    while IFS= read -r line; do
        [[ -n "${line}" ]] && boot_args+=("${line}")
    done < "${REPORT_DIR}/boot_args.txt"

    local -a net_args=()
    if [[ -n "${SIDECAR_NAME}" ]]; then
        net_args=(--network "container:${SIDECAR_NAME}")
    else
        net_args=(-p "127.0.0.1:${ADB_PORT}:5555")
    fi

    docker run -d \
        --name "${CONTAINER_NAME}" \
        --privileged \
        --memory "${MEM_LIMIT}" \
        --cpus "${CPU_LIMIT}" \
        -v "${DATA_DIR}:/data" \
        "${net_args[@]}" \
        "${REDROID_IMAGE}" \
        androidboot.redroid_fps=30 \
        androidboot.redroid_gpu_mode=guest \
        androidboot.use_memfd=true \
        ro.setupwizard.mode=DISABLED \
        "${boot_args[@]}" \
        >"${REPORT_DIR}/container_id.txt"
}

wait_for_android_boot() {
    log "Connecting ADB (${ADB_SERIAL}) and waiting for Android boot (timeout=${BOOT_TIMEOUT}s)..."
    local elapsed=0
    while (( elapsed < BOOT_TIMEOUT )); do
        adb connect "${ADB_SERIAL}" >/dev/null 2>&1 || true
        if adb -s "${ADB_SERIAL}" get-state 2>/dev/null | grep -q '^device$'; then
            break
        fi
        sleep 2
        elapsed=$((elapsed + 2))
    done

    timeout "${BOOT_TIMEOUT}" adb -s "${ADB_SERIAL}" wait-for-device || die "ADB wait-for-device timed out"

    elapsed=0
    while (( elapsed < BOOT_TIMEOUT )); do
        local completed
        completed="$(adb -s "${ADB_SERIAL}" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r\n' || true)"
        if [[ "${completed}" == "1" ]]; then
            log "Android boot completed in ~${elapsed}s."
            # Give GMS / PackageManager a brief settle window on first boot.
            sleep 8
            return 0
        fi
        sleep 2
        elapsed=$((elapsed + 2))
    done
    die "Timed out waiting for sys.boot_completed=1 after ${BOOT_TIMEOUT}s"
}

apply_and_verify_realism() {
    log "Applying runtime realism profile and verifying..."
    PYTHONPATH="${REPO_ROOT}" "${PYTHON_BIN}" -m realism.apply_profile \
        --profile "${REPORT_DIR}/profile.json" \
        --adb "${ADB_SERIAL}" \
        --json \
        >"${REPORT_DIR}/realism_apply.json" || warn "realism.apply_profile returned non-zero (see realism_apply.json)"

    PYTHONPATH="${REPO_ROOT}" "${PYTHON_BIN}" -m realism.verify_device \
        --profile "${REPORT_DIR}/profile.json" \
        --adb "${ADB_SERIAL}" \
        --out "${REPORT_DIR}/realism_verify.json" \
        >"${REPORT_DIR}/realism_verify.txt" || warn "realism.verify_device reported FAIL/WARN (see realism_verify.txt)"
}

check_egress_ip() {
    log "Checking egress IP (Android, proxy sidecar, and host)..."
    local android_ip sidecar_ip host_ip
    android_ip="$(adb -s "${ADB_SERIAL}" shell 'curl -s -m 10 https://api.ipify.org 2>/dev/null || toybox wget -qO- http://api.ipify.org 2>/dev/null || true' | tr -d '\r\n')"
    if [[ -n "${SIDECAR_NAME}" ]]; then
        sidecar_ip="$(docker exec "${SIDECAR_NAME}" wget -qO- -T10 https://api.ipify.org 2>/dev/null | tr -d '\r\n' || true)"
    else
        sidecar_ip=""
    fi
    host_ip="$(curl -s -m 10 https://api.ipify.org 2>/dev/null | tr -d '\r\n' || true)"

    cat >"${REPORT_DIR}/egress_ip.txt" <<EOF
android_egress_ip=${android_ip:-unavailable}
sidecar_egress_ip=${sidecar_ip:-not_used}
host_egress_ip=${host_ip:-unavailable}
EOF
    log "Egress IPs recorded in egress_ip.txt (android=${android_ip:-unavailable}, sidecar=${sidecar_ip:-not_used})"
}

install_redotpay() {
    log "Recording RedotPay APK SHA-256 and installing..."
    sha256sum "${APK_PATH}" >"${REPORT_DIR}/redotpay_apk.sha256"

    local install_out
    if install_out="$(adb -s "${ADB_SERIAL}" install -r -g "${APK_PATH}" 2>&1)"; then
        printf '%s\n' "${install_out}" >"${REPORT_DIR}/redotpay_install.txt"
        log "RedotPay APK installed successfully."
    else
        printf '%s\n' "${install_out}" >"${REPORT_DIR}/redotpay_install.txt"
        warn "RedotPay APK install failed (see redotpay_install.txt); continuing diagnostics."
        return 1
    fi

    # Verify package name exists; auto-discover if user provided a repackaged/different pkg id.
    if ! adb -s "${ADB_SERIAL}" shell pm list packages | tr -d '\r' | grep -qx "package:${REDOTPAY_PKG}"; then
        local guessed
        guessed="$(adb -s "${ADB_SERIAL}" shell pm list packages | tr -d '\r' | grep -i 'redot' | head -n 1 | sed 's/^package://' || true)"
        if [[ -n "${guessed}" ]]; then
            warn "Package ${REDOTPAY_PKG} not found; detected ${guessed} instead."
            REDOTPAY_PKG="${guessed}"
        fi
    fi
    printf '%s\n' "${REDOTPAY_PKG}" >"${REPORT_DIR}/redotpay_package.txt"
}

install_and_run_spic() {
    if [[ "${SKIP_SPIC}" == "1" ]]; then
        log "Skipping Play Integrity Checker (--skip-spic)."
        return 0
    fi

    local apk_file="${SPIC_APK_PATH:-${OUT_BASE}/spic-v1.4.0.apk}"
    if [[ -z "${SPIC_APK_PATH}" ]]; then
        if [[ ! -f "${apk_file}" ]]; then
            log "Downloading SPIC v1.4.0 from ${SPIC_URL}..."
            curl -fLsS --retry 2 --max-time 60 "${SPIC_URL}" -o "${apk_file}" || {
                warn "Failed to download SPIC APK; skipping Play Integrity Checker."
                return 0
            }
        fi
        local actual_sha
        actual_sha="$(sha256sum "${apk_file}" | awk '{print $1}')"
        if [[ "${actual_sha}" != "${SPIC_SHA256}" ]]; then
            rm -f "${apk_file}"
            die "SPIC SHA-256 mismatch! expected=${SPIC_SHA256} actual=${actual_sha}"
        fi
        log "SPIC APK SHA-256 verified (${SPIC_SHA256})."
    fi

    sha256sum "${apk_file}" >"${REPORT_DIR}/spic_apk.sha256"
    adb -s "${ADB_SERIAL}" install -r "${apk_file}" >"${REPORT_DIR}/spic_install.txt" 2>&1 || {
        warn "SPIC install failed (see spic_install.txt)."
        return 0
    }

    log "Launching SPIC (${SPIC_PKG}) and capturing initial screen..."
    adb -s "${ADB_SERIAL}" shell monkey -p "${SPIC_PKG}" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1 || true
    sleep 5
    adb -s "${ADB_SERIAL}" exec-out screencap -p >"${REPORT_DIR}/spic_initial.png" || true
    adb -s "${ADB_SERIAL}" shell uiautomator dump /sdcard/spic_ui.xml >/dev/null 2>&1 || true
    adb -s "${ADB_SERIAL}" shell cat /sdcard/spic_ui.xml >"${REPORT_DIR}/spic_ui.xml" 2>/dev/null || true

    cat >"${REPORT_DIR}/play_integrity_note.txt" <<EOF
SPIC (Simple Play Integrity Checker) v1.4.0 installed: ${SPIC_PKG}
Source: ${SPIC_URL}
SHA-256: ${SPIC_SHA256}

SPIC requires a manual tap on "Make Play Integrity Request" (and Google Play Services initialized).
To complete the manual verdict check without automation:
  1. Forward ADB over SSH from your laptop:
       ssh -L ${ADB_PORT}:127.0.0.1:${ADB_PORT} <user>@<vps-ip>
  2. View screen with scrcpy:
       adb connect 127.0.0.1:${ADB_PORT} && scrcpy -s 127.0.0.1:${ADB_PORT}
  3. Tap "Make Play Integrity Request" in SPIC, then capture verdict:
       adb -s 127.0.0.1:${ADB_PORT} exec-out screencap -p > spic_verdict.png
       adb -s 127.0.0.1:${ADB_PORT} shell uiautomator dump /sdcard/spic_verdict.xml
       adb -s 127.0.0.1:${ADB_PORT} shell cat /sdcard/spic_verdict.xml > spic_verdict.xml
EOF
    adb -s "${ADB_SERIAL}" shell am force-stop "${SPIC_PKG}" >/dev/null 2>&1 || true
}

launch_redotpay_once() {
    local run_idx="$1"
    log "RedotPay launch test ${run_idx}/${LAUNCH_RUNS} (pkg=${REDOTPAY_PKG})..."
    adb -s "${ADB_SERIAL}" shell am force-stop "${REDOTPAY_PKG}" >/dev/null 2>&1 || true
    adb -s "${ADB_SERIAL}" logcat -c >/dev/null 2>&1 || true

    # Prefer explicit resolved launcher activity, fallback to monkey.
    local launcher
    launcher="$(adb -s "${ADB_SERIAL}" shell cmd package resolve-activity --brief "${REDOTPAY_PKG}" 2>/dev/null | tr -d '\r' | tail -n 1 || true)"
    if [[ "${launcher}" == *"/"* ]]; then
        adb -s "${ADB_SERIAL}" shell am start -W -n "${launcher}" >"${REPORT_DIR}/launch_run${run_idx}.txt" 2>&1 || true
    else
        adb -s "${ADB_SERIAL}" shell monkey -p "${REDOTPAY_PKG}" -c android.intent.category.LAUNCHER 1 >"${REPORT_DIR}/launch_run${run_idx}.txt" 2>&1 || true
    fi

    sleep "${LAUNCH_WAIT}"

    # Capture foreground focus, screenshot, UI hierarchy XML, logcat (last 2000 lines), docker stats
    adb -s "${ADB_SERIAL}" shell dumpsys window displays 2>/dev/null | grep -E 'mCurrentFocus|mFocusedApp' >"${REPORT_DIR}/focus_run${run_idx}.txt" || true
    adb -s "${ADB_SERIAL}" exec-out screencap -p >"${REPORT_DIR}/redotpay_run${run_idx}.png" || warn "screencap failed on run ${run_idx}"
    adb -s "${ADB_SERIAL}" shell uiautomator dump "/sdcard/redotpay_run${run_idx}_ui.xml" >/dev/null 2>&1 || true
    adb -s "${ADB_SERIAL}" shell cat "/sdcard/redotpay_run${run_idx}_ui.xml" >"${REPORT_DIR}/redotpay_run${run_idx}_ui.xml" 2>/dev/null || true
    adb -s "${ADB_SERIAL}" logcat -d -t 2000 >"${REPORT_DIR}/logcat_run${run_idx}.txt" 2>/dev/null || true
    docker stats --no-stream --format '{{.Name}}\tCPU={{.CPUPerc}}\tMEM={{.MemUsage}}\tMEM_PCT={{.MemPerc}}' "${CONTAINER_NAME}" \
        >>"${REPORT_DIR}/docker_stats.txt" 2>/dev/null || true
}

collect_system_diagnostics() {
    log "Collecting system diagnostics (getprop, packages, dumpsys, logcat)..."
    adb -s "${ADB_SERIAL}" shell getprop >"${REPORT_DIR}/getprop.txt" 2>/dev/null || true
    adb -s "${ADB_SERIAL}" shell pm list packages -f >"${REPORT_DIR}/packages.txt" 2>/dev/null || true
    adb -s "${ADB_SERIAL}" shell dumpsys package "${REDOTPAY_PKG}" >"${REPORT_DIR}/dumpsys_redotpay.txt" 2>/dev/null || true
    adb -s "${ADB_SERIAL}" logcat -d -t 2000 >"${REPORT_DIR}/logcat_full_2000.txt" 2>/dev/null || true
    grep -iE 'redotpay|integrity|safetynet|root|magisk|zygisk|su\b|emulator|goldfish|ranchu|redroid|frida|xposed|FATAL EXCEPTION|AndroidRuntime|ANR in' \
        "${REPORT_DIR}/logcat_full_2000.txt" >"${REPORT_DIR}/logcat_filtered.txt" || true

    # Final resource snapshot
    docker stats --no-stream --format '{{.Name}}\tCPU={{.CPUPerc}}\tMEM={{.MemUsage}}\tMEM_PCT={{.MemPerc}}' "${CONTAINER_NAME}" \
        >>"${REPORT_DIR}/docker_stats.txt" 2>/dev/null || true
    uname -a >"${REPORT_DIR}/host_info.txt"
    free -h >>"${REPORT_DIR}/host_info.txt"
}

analyze_and_pack() {
    log "Analyzing collected artifacts..."
    if [[ -f "${SCRIPT_DIR}/analyze_report.py" ]]; then
        PYTHONPATH="${REPO_ROOT}" "${PYTHON_BIN}" "${SCRIPT_DIR}/analyze_report.py" \
            "${REPORT_DIR}" \
            --json-out "${REPORT_DIR}/summary.json" \
            --md-out "${REPORT_DIR}/summary.md" || warn "analyze_report.py reported FAIL items (see summary.md)"
    fi

    log "Packing report archive: ${TAR_PATH}"
    tar -czf "${TAR_PATH}" -C "${OUT_BASE}" "$(basename "${REPORT_DIR}")"

    local host_name
    host_name="$(hostname -I 2>/dev/null | awk '{print $1}' || echo '<vps-ip>')"
    cat <<EOF

============================================================
PoC report ready:
  Dir : ${REPORT_DIR}
  Tar : ${TAR_PATH}
  SCP : scp root@${host_name}:${TAR_PATH} ./
Next: review summary.md + screenshots + scripts/poc/checklist.md
      (Container ${CONTAINER_NAME} left running on ${ADB_SERIAL} unless --cleanup was passed.)
============================================================
EOF
}

main() {
    preflight
    generate_profile
    start_proxy_sidecar_if_needed
    start_redroid_container
    wait_for_android_boot
    apply_and_verify_realism
    check_egress_ip
    if install_redotpay; then
        for i in $(seq 1 "${LAUNCH_RUNS}"); do
            launch_redotpay_once "${i}"
        done
    fi
    install_and_run_spic
    collect_system_diagnostics
    analyze_and_pack
}

main "$@"
