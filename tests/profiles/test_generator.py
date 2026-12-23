from profiles.generator import generate_profile
from profiles.luhn import imei_is_valid
from profiles.library import list_template_ids
from profiles.registry import IdentityRegistry
from profiles.validator import validate_profile


def test_generation_is_deterministic(tmp_path):
    registry = IdentityRegistry(tmp_path / "reg.sqlite")
    first = generate_profile(
        "samsung-galaxy-a54",
        seed="seed-a",
        instance_id="lab-det-1",
        registry=registry,
    )
    registry.close()
    registry = IdentityRegistry(tmp_path / "reg2.sqlite")
    second = generate_profile(
        "samsung-galaxy-a54",
        seed="seed-a",
        instance_id="lab-det-1",
        registry=registry,
    )
    registry.close()
    assert first.identity.imei == second.identity.imei
    assert first.identity.serial == second.identity.serial
    assert first.identity.android_id == second.identity.android_id
    assert first.identity.wifi_mac == second.identity.wifi_mac


def test_generate_100_profiles_unique_and_luhn(tmp_path):
    registry = IdentityRegistry(tmp_path / "reg.sqlite")
    ids = list_template_ids()
    imeis: set[str] = set()
    macs: set[str] = set()
    android_ids: set[str] = set()
    serials: set[str] = set()
    for index in range(100):
        template_id = ids[index % len(ids)]
        profile = generate_profile(
            template_id,
            seed=f"batch-{index}",
            instance_id=f"lab-100-{index:03d}",
            registry=registry,
        )
        report = validate_profile(profile)
        assert report.ok, report.to_dict()
        ident = profile.identity
        assert ident.imei and imei_is_valid(ident.imei)
        assert ident.imei not in imeis
        imeis.add(ident.imei)
        if ident.imei2:
            assert imei_is_valid(ident.imei2)
            assert ident.imei2 not in imeis
            imeis.add(ident.imei2)
        assert ident.wifi_mac not in macs
        assert ident.bt_mac not in macs
        macs.add(ident.wifi_mac)
        macs.add(ident.bt_mac)
        if ident.android_id:
            assert ident.android_id not in android_ids
            android_ids.add(ident.android_id)
        assert ident.serial not in serials
        serials.add(ident.serial)
        first = int(ident.wifi_mac.split(":")[0], 16)
        assert first & 0x01 == 0
        assert first & 0x02 == 0x02
        if profile.platform == "android":
            mnc = profile.network.mnc.zfill(2)
            assert profile.sim.imsi and profile.sim.imsi.startswith(profile.network.mcc + mnc)
            assert profile.sim.iccid and profile.sim.iccid.startswith("8984" + mnc)
            assert profile.redroid_image
            assert profile.os.release in profile.redroid_image
    registry.close()
    assert len(imeis) >= 100


def test_imsi_iccid_follow_selected_carrier_not_template_default(tmp_path):
    registry = IdentityRegistry(tmp_path / "reg.sqlite")
    seen_carriers: set[str] = set()
    mismatch = 0
    for index in range(40):
        profile = generate_profile(
            "samsung-galaxy-a54",
            seed=f"carrier-{index}",
            instance_id=f"lab-carrier-{index:03d}",
            registry=registry,
        )
        seen_carriers.add(profile.network.carrier)
        prefix = profile.network.mcc + profile.network.mnc.zfill(2)
        issuer = "8984" + profile.network.mnc.zfill(2)
        if not profile.sim.imsi.startswith(prefix) or not profile.sim.iccid.startswith(issuer):
            mismatch += 1
        report = validate_profile(profile)
        assert report.ok, report.to_dict()
        assert not any(issue.code in {"imsi_mccmnc", "iccid_issuer"} for issue in report.issues)
    registry.close()
    assert mismatch == 0
    assert len(seen_carriers) >= 2
