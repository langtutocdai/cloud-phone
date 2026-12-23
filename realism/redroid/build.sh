#!/usr/bin/env bash
# Build the realism Redroid image on a Linux ARM64 host (Docker installed, binder_linux loaded).
#   BASE_IMAGE=redroid/redroid:13.0.0_64only-arm64 TAG=cloudphone/redroid-realism:13 ./build.sh
# Steps: extract every build.prop from BASE_IMAGE -> scrub emulator strings + set defaults -> overlay/ -> docker build.
set -euo pipefail

BASE_IMAGE="${BASE_IMAGE:-redroid/redroid:13.0.0_64only-arm64}"
TAG="${TAG:-cloudphone/redroid-realism:13}"
TZ_DEFAULT="${TZ_DEFAULT:-Asia/Ho_Chi_Minh}"
LOCALE_DEFAULT="${LOCALE_DEFAULT:-vi-VN}"
HERE="$(cd "$(dirname "$0")" && pwd)"
OVERLAY="$HERE/overlay"

rm -rf "$OVERLAY" && mkdir -p "$OVERLAY"
cid="$(docker create "$BASE_IMAGE")"
trap 'docker rm -f "$cid" >/dev/null 2>&1 || true' EXIT

mapfile -t PROPS < <(docker export "$cid" | tar -t | grep -E '(^|/)build\.prop$')
[ "${#PROPS[@]}" -gt 0 ] || { echo "no build.prop found in $BASE_IMAGE" >&2; exit 1; }

for rel in "${PROPS[@]}"; do
  mkdir -p "$OVERLAY/$(dirname "$rel")"
  docker cp "$cid:/$rel" "$OVERLAY/$rel"
  # Cosmetic keys only. Never touch ro.hardware.* / HAL selectors (gralloc/egl/vulkan) - boot breaks.
  sed -i -E \
    -e 's/^(ro\.build\.(host))=.*/\1=abfarm-release-rbe-64/' \
    -e 's/^(ro\.build\.(user))=.*/\1=android-build/' \
    -e 's/^(ro\.([a-z_]+\.)?build\.tags)=.*/\1=release-keys/' \
    -e '/^ro\.([a-z_]+\.)?build\.(flavor|product|description|display\.id)=/{/(redroid|generic|goldfish|ranchu|sdk_gphone)/d}' \
    -e '/^ro\.product\.([a-z_]+\.)?(brand|manufacturer|model|device|name)=/{/(redroid|generic|goldfish|ranchu|sdk_gphone)/d}' \
    "$OVERLAY/$rel"
done

SYS_PROP="$OVERLAY/system/build.prop"
if [ -f "$SYS_PROP" ]; then
  sed -i -E '/^persist\.sys\.timezone=/d; /^ro\.product\.locale=/d' "$SYS_PROP"
  printf '\n# cloudphone realism defaults\npersist.sys.timezone=%s\nro.product.locale=%s\n' "$TZ_DEFAULT" "$LOCALE_DEFAULT" >> "$SYS_PROP"
fi

echo "Remaining emulator strings (should only be HAL selectors):"
grep -RniE 'redroid|goldfish|ranchu|generic' "$OVERLAY" || true

docker build --build-arg BASE_IMAGE="$BASE_IMAGE" -t "$TAG" "$HERE"
echo "built $TAG -> set REDROID_IMAGE=$TAG in worker env"
