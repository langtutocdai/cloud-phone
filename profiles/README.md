# Device profiles

Lab pack for Cloud Phone: SKU templates + deterministic identity generator.

## CLI

From repo root:

```text
python -m profiles list
python -m profiles generate --template samsung-galaxy-a54 --out file.json --seed demo
python -m profiles generate --batch 10 --out-dir out --seed demo
python -m profiles validate --report profiles-report.json
```

`profiles/cli.py` accepts the same arguments.

## What is generated

Each profile binds one template (brand/model/device/board/hardware/SoC/GPU/display/OS/fingerprint) to a lab instance identity:

- IMEI 15 digits, Luhn-valid, TAC from the public TAC catalog for that model
- serial by OEM family
- `android_id` 16 hex (Android)
- Wi-Fi / BT MAC locally-administered unicast
- VN carrier / `vi-VN` / `Asia/Ho_Chi_Minh` by default; IMSI MCC/MNC and ICCID issuer follow the selected carrier
- `redroid_image` hint from the template Android release (Docker Hub `redroid/redroid:<ver>.0.0_64only-latest`; Hub has no `*-arm64` tag). Worker default image remains Android 13 until the runtime is switched.

Same `template_id` + `seed` + `instance_id` rebuilds the same identity. SQLite registry (`profiles/.registry.sqlite`) blocks reuse.

## Data sources

- `docs/device_profile_research.md` (schema, consistency rules, A54/Pixel/Redmi/OPPO samples)
- GSMArena / OEM public specs for display, SoC, battery
- Google Play supported devices CSV for model/codename
- Public TAC catalog [MoazEb/tac-database](https://github.com/MoazEb/tac-database) (community, not GSMA official)
- AOSP build numbers for SDK ↔ Android version

IMEI / serial / MAC / Android ID are synthetic. No real-user identifiers.

## Limits

- 119 templates (116 Android + 3 iPhone web mocks). Priority is Android.
- Most fingerprints follow OEM pattern (`oem_pattern`), not a firmware dump. A54 Android 16 uses the public incremental/build id from the research note.
- `densityDpi` is measured only for A54 (450). Other values are OEM-bucket estimates; physical ppi is stored as `xdpi`/`ydpi`.
- TAC DB is community-maintained and incomplete. IMEI is `imei_scope=lab` and must not be used on a public mobile network.
- Profiles do not create Play Integrity, Key Attestation, or Widevine L1.
- iPhone entries are web/UA mocks only. iOS is not emulated by this project.
- Rebuild library: `python profiles/library/build_templates.py path/to/tac_full.csv`
