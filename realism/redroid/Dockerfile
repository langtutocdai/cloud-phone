# Cloud Phone realism base image = Redroid + scrubbed build.prop overlay.
# Do not build by hand: run realism/redroid/build.sh on a Linux ARM64 host (it creates overlay/).
#
# Per-device identity (model, fingerprint, serial, SIM...) is NOT baked here; it is passed as
# container boot args from the DeviceProfile (realism.apply_profile.boot_args / worker/profile_apply.py).
# This image only removes default redroid/generic strings and sets VN locale/timezone defaults.
#
# GMS/MicroG/Magisk: build BASE_IMAGE first with https://github.com/ayasa520/redroid-script
# (e.g. `-g` MindTheGapps, `-mg` MicroG, `-m` Magisk -> gives `resetprop` for runtime ro.* fixes).
ARG BASE_IMAGE=redroid/redroid:13.0.0_64only-arm64
FROM ${BASE_IMAGE}
COPY overlay/ /
LABEL org.opencontainers.image.title="cloudphone-redroid-realism" \
      cloudphone.realism.overlay="build.prop-scrub"
