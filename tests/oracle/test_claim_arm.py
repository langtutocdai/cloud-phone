"""Unit tests for A1 claim helpers. Mocks OCI CLI; no real Oracle account."""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from claim_arm import (
    ClaimConfig,
    CommandResult,
    ConfigError,
    build_launch_args,
    claim_loop,
    classify_error,
    extract_ad_names,
    extract_instance_id,
    extract_public_ip,
    load_config,
    parse_availability_domains,
    parse_env_file,
    pick_ad,
    sleep_seconds,
)


def _cfg(tmp_path: Path, **overrides: object) -> ClaimConfig:
    key = tmp_path / "id_ed25519.pub"
    key.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITest cloud-phone\n", encoding="utf-8")
    values: dict[str, object] = {
        "compartment_ocid": "ocid1.compartment.oc1..test",
        "subnet_ocid": "ocid1.subnet.oc1..test",
        "ssh_public_key_path": key,
        "image_ocid": "ocid1.image.oc1..test",
        "display_name": "cloud-phone-a1",
        "availability_domains": ["AD-1", "AD-2", "AD-3"],
        "shape": "VM.Standard.A1.Flex",
        "ocpu": 4,
        "ram_gb": 24,
        "boot_volume_gb": 200,
        "sleep_secs": 0.0,
        "jitter_secs": 0.0,
        "assign_public_ip": True,
        "oci_cli": "oci",
        "oci_timeout_secs": 5,
        "vnic_wait_secs": 5,
        "log_file": None,
        "log_max_bytes": 1024,
        "log_backup_count": 1,
        "max_attempts": 6,
        "telegram_bot_token": "",
        "telegram_chat_id": "",
    }
    values.update(overrides)
    return ClaimConfig(**values)  # type: ignore[arg-type]


class FakeOci:
    def __init__(self, launch_results: list[CommandResult], vnics: CommandResult | None = None) -> None:
        self.launch_results = list(launch_results)
        self.vnics = vnics or CommandResult(
            0,
            json.dumps({"data": [{"public-ip": "203.0.113.10"}]}),
            "",
        )
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str] | tuple[str, ...], timeout_secs: int) -> CommandResult:
        self.calls.append(list(argv))
        joined = " ".join(argv)
        if "availability-domain" in joined and "list" in joined:
            return CommandResult(
                0,
                json.dumps({"data": [{"name": "AD-1"}, {"name": "AD-2"}]}),
                "",
            )
        if "list-vnics" in joined:
            return self.vnics
        if "launch" in joined:
            if not self.launch_results:
                return CommandResult(1, "", "Out of host capacity.")
            return self.launch_results.pop(0)
        return CommandResult(1, "", f"unexpected command: {joined}")


def test_pick_ad_round_robins() -> None:
    ads = ["AD-1", "AD-2", "AD-3"]
    assert [pick_ad(ads, i) for i in range(7)] == [
        "AD-1",
        "AD-2",
        "AD-3",
        "AD-1",
        "AD-2",
        "AD-3",
        "AD-1",
    ]


def test_pick_ad_rejects_empty() -> None:
    with pytest.raises(ConfigError):
        pick_ad([], 0)


def test_parse_availability_domains_splits_common_separators() -> None:
    assert parse_availability_domains("AD-1, AD-2;AD-3") == ["AD-1", "AD-2", "AD-3"]
    assert parse_availability_domains("") == []
    assert parse_availability_domains(None) == []


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ('{"code":"InternalError","message":"Out of host capacity."}', "capacity"),
        ("Out of capacity for shape VM.Standard.A1.Flex in availability domain AD-1", "capacity"),
        ("ServiceError: LimitExceeded: standard-a1-core-count", "limit"),
        ("Too many requests for the user", "limit"),
        ("NotAuthenticated: The required information to complete authentication was not provided", "fatal"),
        ("connection reset by peer", "retry"),
    ],
)
def test_classify_error(text: str, kind: str) -> None:
    assert classify_error(text) == kind


def test_sleep_seconds_stays_within_jitter_window() -> None:
    rng = random.Random(0)
    samples = [sleep_seconds(60, 15, rng) for _ in range(20)]
    assert all(60 <= value <= 75 for value in samples)
    assert min(samples) != max(samples)


def test_extract_helpers() -> None:
    assert extract_ad_names({"data": [{"name": "kIdk:AP-SINGAPORE-1-AD-1"}]}) == [
        "kIdk:AP-SINGAPORE-1-AD-1"
    ]
    assert extract_instance_id({"data": {"id": "ocid1.instance.oc1..abc"}}) == "ocid1.instance.oc1..abc"
    assert extract_public_ip({"data": [{"public-ip": "198.51.100.8"}]}) == "198.51.100.8"
    assert extract_public_ip({"data": [{}]}) is None


def test_load_config_reads_env_file_and_requires_fields(tmp_path: Path) -> None:
    key = tmp_path / "key.pub"
    key.write_text("ssh-ed25519 AAAA test\n", encoding="utf-8")
    env_file = tmp_path / "oracle.env"
    env_file.write_text(
        "\n".join(
            [
                "COMPARTMENT_OCID=ocid1.compartment.oc1..file",
                "SUBNET_OCID=ocid1.subnet.oc1..file",
                f"SSH_PUBLIC_KEY_PATH={key}",
                "IMAGE_OCID=ocid1.image.oc1..file",
                "OCPU=4",
                "RAM_GB=24",
                "BOOT_VOLUME_GB=200",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    cfg = load_config(environ={}, env_file=env_file)
    assert cfg.compartment_ocid.endswith("file")
    assert cfg.ocpu == 4
    assert cfg.ram_gb == 24
    assert cfg.shape == "VM.Standard.A1.Flex"

    with pytest.raises(ConfigError):
        load_config(environ={}, env_file=None)


def test_parse_env_file_skips_comments(tmp_path: Path) -> None:
    path = tmp_path / "x.env"
    path.write_text("# secret comment\nexport DISPLAY_NAME=phone\nEMPTY=\n", encoding="utf-8")
    parsed = parse_env_file(path)
    assert parsed["DISPLAY_NAME"] == "phone"
    assert parsed["EMPTY"] == ""


def test_build_launch_args_includes_flex_shape(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    args = build_launch_args(cfg, "AD-2")
    assert args[args.index("--shape") + 1] == "VM.Standard.A1.Flex"
    assert args[args.index("--availability-domain") + 1] == "AD-2"
    shape_config = json.loads(args[args.index("--shape-config") + 1])
    assert shape_config == {"ocpus": 4, "memoryInGBs": 24}
    assert args[args.index("--boot-volume-size-in-gbs") + 1] == "200"


def test_claim_loop_retries_capacity_then_succeeds(tmp_path: Path) -> None:
    fake = FakeOci(
        [
            CommandResult(1, "", '{"code":"InternalError","message":"Out of host capacity."}'),
            CommandResult(1, "", "Out of capacity for shape VM.Standard.A1.Flex"),
            CommandResult(0, json.dumps({"data": {"id": "ocid1.instance.oc1..ok"}}), ""),
        ]
    )
    sleeps: list[float] = []
    cfg = _cfg(tmp_path)
    code = claim_loop(cfg, runner=fake, sleeper=sleeps.append, rng=random.Random(1))
    assert code == 0
    launch_ads = [
        call[call.index("--availability-domain") + 1]
        for call in fake.calls
        if "launch" in call
    ]
    assert launch_ads == ["AD-1", "AD-2", "AD-3"]
    assert len(sleeps) == 2


def test_claim_loop_retries_limit_errors(tmp_path: Path) -> None:
    fake = FakeOci(
        [
            CommandResult(1, "", "LimitExceeded: You have exceeded the service limit"),
            CommandResult(0, json.dumps({"data": {"id": "ocid1.instance.oc1..ok"}}), ""),
        ]
    )
    cfg = _cfg(tmp_path, availability_domains=["AD-1"], sleep_secs=1.0)
    sleeps: list[float] = []
    code = claim_loop(cfg, runner=fake, sleeper=sleeps.append, rng=random.Random(0))
    assert code == 0
    assert sleeps and sleeps[0] >= 2.0


def test_claim_loop_stops_on_fatal_auth_error(tmp_path: Path) -> None:
    fake = FakeOci(
        [CommandResult(1, "", "NotAuthenticated: missing credentials")],
    )
    cfg = _cfg(tmp_path)
    code = claim_loop(cfg, runner=fake, sleeper=lambda _s: None, rng=random.Random(0))
    assert code == 1
    assert sum(1 for call in fake.calls if "launch" in call) == 1


def test_claim_loop_fetches_ads_when_unset(tmp_path: Path) -> None:
    fake = FakeOci(
        [CommandResult(0, json.dumps({"data": {"id": "ocid1.instance.oc1..ok"}}), "")],
    )
    cfg = _cfg(tmp_path, availability_domains=[])
    code = claim_loop(cfg, runner=fake, sleeper=lambda _s: None, rng=random.Random(0))
    assert code == 0
    assert any("availability-domain" in call and "list" in call for call in fake.calls)
    launch = next(call for call in fake.calls if "launch" in call)
    assert launch[launch.index("--availability-domain") + 1] == "AD-1"


def test_claim_loop_respects_max_attempts(tmp_path: Path) -> None:
    fake = FakeOci([])
    cfg = _cfg(tmp_path, max_attempts=3, availability_domains=["AD-1", "AD-2"])
    code = claim_loop(cfg, runner=fake, sleeper=lambda _s: None, rng=random.Random(0))
    assert code == 2
    assert sum(1 for call in fake.calls if "launch" in call) == 3
