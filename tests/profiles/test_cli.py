import json
from pathlib import Path

from profiles.cli import main


def test_cli_list_generate_validate(tmp_path, capsys):
    assert main(["list"]) == 0
    out = tmp_path / "a54.json"
    registry = tmp_path / "reg.sqlite"
    assert (
        main(
            [
                "generate",
                "--template",
                "samsung-galaxy-a54",
                "--out",
                str(out),
                "--seed",
                "cli-seed",
                "--instance-id",
                "lab-cli-1",
                "--registry",
                str(registry),
            ]
        )
        == 0
    )
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["identity"]["model"] == "SM-A546B"
    assert data["identity"]["imei_scope"] == "lab"
    report_path = tmp_path / "report.json"
    assert main(["validate", "--profile", str(out), "--report", str(report_path)]) == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["ok"] is True


def test_cli_batch(tmp_path):
    out_dir = tmp_path / "batch"
    registry = tmp_path / "reg.sqlite"
    assert (
        main(
            [
                "generate",
                "--batch",
                "3",
                "--out-dir",
                str(out_dir),
                "--seed",
                "batch",
                "--registry",
                str(registry),
            ]
        )
        == 0
    )
    files = list(Path(out_dir).glob("*.json"))
    assert len(files) == 3
