from profiles.generator import generate_profile
from profiles.registry import IdentityRegistry
from profiles.validator import validate_library, validate_profile, validate_template


def test_library_validator_passes():
    report = validate_library()
    assert report.ok, report.to_dict()


def test_validator_catches_gpu_and_tac_and_fingerprint(tmp_path):
    registry = IdentityRegistry(tmp_path / "reg.sqlite")
    profile = generate_profile(
        "samsung-galaxy-a54",
        seed="bad-case",
        instance_id="lab-bad-1",
        registry=registry,
    )
    registry.close()

    broken = profile.model_dump()
    broken["soc"]["gpu_renderer"] = "Adreno 740"
    broken["identity"]["imei"] = "990000011234567"
    broken["identity"]["fingerprint"] = "google/shiba/shiba:16/BP2A.250605.031/1:user/release-keys"
    broken["display"]["width_px"] = 1440
    broken["display"]["height_px"] = 3200
    report = validate_profile(broken)
    codes = {issue.code for issue in report.issues if issue.level == "error"}
    assert not report.ok
    assert "gpu_mismatch" in codes or "schema" in codes
    assert "imei_luhn" in codes or "tac_mismatch" in codes or "schema" in codes
    assert "fingerprint_mismatch" in codes or "schema" in codes
    assert "display_mismatch" in codes or "schema" in codes


def test_validator_catches_imsi_iccid_carrier_mismatch(tmp_path):
    registry = IdentityRegistry(tmp_path / "reg.sqlite")
    profile = generate_profile(
        "samsung-galaxy-a54",
        seed="imsi-mismatch",
        instance_id="lab-imsi-1",
        registry=registry,
    )
    registry.close()

    broken = profile.model_dump()
    broken["network"]["carrier"] = "MobiFone"
    broken["network"]["mnc"] = "01"
    broken["sim"]["imsi"] = "45204" + broken["sim"]["imsi"][5:]
    broken["sim"]["iccid"] = "898404" + broken["sim"]["iccid"][6:]
    report = validate_profile(broken)
    codes = {issue.code for issue in report.issues if issue.level == "error"}
    assert not report.ok
    assert "imsi_mccmnc" in codes
    assert "iccid_issuer" in codes


def test_validator_warns_when_android_release_mismatches_redroid_image(tmp_path):
    registry = IdentityRegistry(tmp_path / "reg.sqlite")
    profile = generate_profile(
        "samsung-galaxy-a54",
        seed="redroid-mismatch",
        instance_id="lab-redroid-1",
        registry=registry,
    )
    registry.close()
    assert profile.os.release == "16"
    assert profile.redroid_image == "redroid/redroid:16.0.0_64only-latest"
    assert profile.redroid_image_exact is True

    broken = profile.model_dump()
    broken["redroid_image"] = "redroid/redroid:13.0.0_64only-latest"
    broken["redroid_image_exact"] = False
    report = validate_profile(broken)
    warnings = {issue.code for issue in report.issues if issue.level == "warning"}
    assert "redroid_image_mismatch" in warnings
    assert "redroid_image_inexact" in warnings


def test_template_rejects_a54_wrong_resolution():
    from profiles.library import get_template

    template = get_template("samsung-galaxy-a54").model_dump()
    template["display"]["width_px"] = 1440
    template["display"]["height_px"] = 3200
    report = validate_template(template)
    assert not report.ok
    assert any(issue.code == "sku_display" for issue in report.issues)
