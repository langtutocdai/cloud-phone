"""Export generated profiles as worker-ready JSON."""

from __future__ import annotations

from pathlib import Path

from profiles.generator import generate_batch, generate_profile, write_profile
from profiles.registry import IdentityRegistry
from profiles.schema import DeviceProfile


def export_one(
    template_id: str,
    out: str | Path,
    seed: str | int | None = None,
    instance_id: str | None = None,
    region: str = "vn",
    registry_path: str | Path | None = None,
) -> DeviceProfile:
    registry = IdentityRegistry(registry_path) if registry_path else IdentityRegistry()
    try:
        profile = generate_profile(
            template_id,
            seed=seed,
            instance_id=instance_id,
            region=region,
            registry=registry,
        )
        write_profile(profile, out)
        return profile
    finally:
        registry.close()


def export_batch(
    count: int,
    out_dir: str | Path,
    template_id: str | None = None,
    seed: str | int | None = None,
    region: str = "vn",
    registry_path: str | Path | None = None,
) -> list[Path]:
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    registry = IdentityRegistry(registry_path) if registry_path else IdentityRegistry()
    written: list[Path] = []
    try:
        profiles = generate_batch(
            count,
            template_id=template_id,
            seed=seed,
            region=region,
            registry=registry,
        )
        for profile in profiles:
            path = directory / f"{profile.instance_id}.json"
            write_profile(profile, path)
            written.append(path)
        return written
    finally:
        registry.close()
