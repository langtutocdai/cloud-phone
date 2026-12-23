"""CLI: list templates, generate profiles, validate library."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from profiles.export import export_batch, export_one
from profiles.library import list_template_ids, load_templates
from profiles.validator import validate_library, validate_profile_files


def _print_report(report) -> int:
    payload = report.to_dict()
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0 if report.ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="profiles", description="Cloud Phone device profile tools")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="List template ids")

    gen = sub.add_parser("generate", help="Generate one profile or a batch")
    gen.add_argument("--template", help="template_id, e.g. samsung-galaxy-a54")
    gen.add_argument("--out", help="output JSON path for a single profile")
    gen.add_argument("--batch", type=int, help="generate N profiles")
    gen.add_argument("--out-dir", help="output directory for batch")
    gen.add_argument("--seed", help="deterministic seed")
    gen.add_argument("--instance-id", help="stable instance id")
    gen.add_argument("--region", default="vn")
    gen.add_argument("--registry", help="SQLite registry path")

    val = sub.add_parser("validate", help="Validate library and optional profile files")
    val.add_argument("--profile", action="append", default=[], help="profile JSON to check")
    val.add_argument("--report", help="write report JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "list":
        templates = load_templates()
        for template_id in list_template_ids():
            item = templates[template_id]
            print(f"{template_id}\t{item.brand}\t{item.model}\t{item.market_name}")
        print(f"# {len(templates)} templates", file=sys.stderr)
        return 0

    if args.command == "generate":
        if args.batch:
            if not args.out_dir:
                print("generate --batch requires --out-dir", file=sys.stderr)
                return 2
            paths = export_batch(
                args.batch,
                args.out_dir,
                template_id=args.template,
                seed=args.seed,
                region=args.region,
                registry_path=args.registry,
            )
            for path in paths:
                print(path)
            return 0
        if not args.template or not args.out:
            print("generate requires --template and --out (or --batch --out-dir)", file=sys.stderr)
            return 2
        export_one(
            args.template,
            args.out,
            seed=args.seed,
            instance_id=args.instance_id,
            region=args.region,
            registry_path=args.registry,
        )
        print(args.out)
        return 0

    if args.command == "validate":
        report = validate_library()
        if args.profile:
            file_report = validate_profile_files([Path(item) for item in args.profile])
            for issue in file_report.issues:
                report.add(issue.level, issue.code, issue.message, issue.path)
        if args.report:
            Path(args.report).write_text(
                json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        return _print_report(report)

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
