from profiles.library import load_templates
from profiles.schema import DeviceTemplate, parse_fingerprint, validate_template_dict


def test_library_has_at_least_100_templates():
    templates = load_templates()
    assert len(templates) >= 100


def test_every_template_validates():
    for template in load_templates().values():
        assert isinstance(template, DeviceTemplate)
        if template.platform == "android":
            parsed = parse_fingerprint(template.firmware.fingerprint)
            assert parsed["device"] == template.device
            assert parsed["release"] == template.os.release
            assert template.os.sdk_int in {33, 34, 35, 36, 37}
            assert template.redroid_image
            assert template.os.release in template.redroid_image
            assert template.redroid_image_exact is True


def test_schema_rejects_bad_tac():
    sample = next(iter(load_templates().values())).model_dump()
    sample["tac"] = "123"
    try:
        validate_template_dict(sample)
        assert False, "expected validation error"
    except Exception as exc:
        assert "tac" in str(exc).lower() or "8 digits" in str(exc)
