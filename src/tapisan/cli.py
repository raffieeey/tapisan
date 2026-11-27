"""Command line interface.

    tapisan scan FILE              # show what would be redacted
    tapisan redact FILE -o out     # write a redacted copy
    tapisan serve                  # run the local proxy + dashboard
    tapisan stats                  # terminal summary
    tapisan demo                   # populate the dashboard with realistic traffic
    tapisan install hermes         # install an agent integration
    tapisan vault status DB        # is a persistent vault in the current format?
    tapisan vault migrate DB       # convert a 1.0.0 vault in place
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import __version__
from .pipeline import Pipeline
from .policy import Policy
from .stats.store import StatsStore, default_store

_SAMPLES: tuple[tuple[str, str], ...] = (
    (
        "MY",
        "Customer Encik Ahmad bin Ali, NRIC 900101-14-5567, phone +60 12-345 6789, "  # noqa: ISC004  # adjacent literals keep each demo example readable.
        "email ahmad.ali@gmail.com. Maybank account 514123456789. He has diabetes and "
        "is applying for a housing loan in Shah Alam 40150.",
    ),
    (
        "MY",
        "Puan Siti Nurhaliza binti Hassan, IC 880322-10-6644, KWSP 12345678, "  # noqa: ISC004  # adjacent literals keep each demo example readable.
        "income tax IG 1234567890. Salary RM 8,500. Address: No 12, Jalan Melati 3, "
        "Taman Sri Indah, 43000 Kajang, Selangor.",
    ),
    (
        "MY",
        "Defendant was charged in court under section 420. MyKad 041111-14-8899. "  # noqa: ISC004  # adjacent literals keep each demo example readable.
        "Vehicle plate WXY 1234. Contact 03-8888 9999.",
    ),
    (
        "SG",
        "Applicant S1234567D, FIN G1234567N, mobile +65 9123 4567, "  # noqa: ISC004  # adjacent literals keep each demo example readable.
        "residing at 10 Anson Road #12-01 Singapore 079903.",
    ),
    (
        "ID",
        "NIK 3175012508900001, NPWP 09.254.294.3-407.000, BPJS 0001234567890, "  # noqa: ISC004  # adjacent literals keep each demo example readable.
        "phone 0812-3456-7890, email budi.santoso@example.co.id.",
    ),
    (
        "TH",
        "เลขบัตรประชาชน 1101700203456, เบอร์โทร 0812345678, ที่อยู่ Bangkok 10110.",
    ),
    (
        "PH",
        "PhilSys 1234-5678-9012-3456, TIN 123-456-789-000, mobile +63 917 123 4567.",
    ),
    (
        "IN",
        "Aadhaar 2345 6789 0123, PAN ABCDE1234F, mobile +91 98765 43210, "  # noqa: ISC004  # adjacent literals keep each demo example readable.
        "address 12 MG Road, Bengaluru 560001.",
    ),
    (
        "US",
        "SSN 123-45-6789, EIN 12-3456789, routing 021000021, card 4111 1111 1111 1111, "  # noqa: ISC004  # adjacent literals keep each demo example readable.
        "email jane.doe@example.com.",
    ),
    (
        "GB",
        "NINO QQ123456C, NHS number 943 476 5919, UTR 1234567890, "  # noqa: ISC004  # adjacent literals keep each demo example readable.
        "sort code 20-00-00, account 12345678.",
    ),
    (
        "AU",
        "TFN 123 456 782, ABN 51 824 753 556, Medicare 2123 45670 1, "  # noqa: ISC004  # adjacent literals keep each demo example readable.
        "mobile +61 412 345 678.",
    ),
)

_HOSTS = ("hermes", "claude-code", "codex")
_PROVIDERS = ("anthropic", "openai")


def _read_text(path: str | None, inline: str | None) -> str:
    if inline is not None:
        return inline
    if path in (None, "-"):
        return sys.stdin.read()
    return Path(path).read_text(encoding="utf-8", errors="replace")


def _policy(args: argparse.Namespace) -> Policy:
    return Policy(
        countries=args.countries,
        score_threshold=args.threshold,
        pdpa_sensitive=not args.no_pdpa,
    )


def cmd_scan(args: argparse.Namespace) -> int:
    pipeline = Pipeline(policy=_policy(args))
    text = _read_text(args.file, args.text)
    if args.json:
        result = pipeline.redact(text)
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return 0
    spans = pipeline.analyze(text)
    if not spans:
        print("No sensitive entities detected.")
        return 0
    for span in spans:
        line = text.count("\n", 0, span.start) + 1
        print(
            f"{span.entity_type:<22} {span.score:>4.2f}  line {line:<4} "
            f"{span.text[:60]!r}"
        )
    print(f"\n{len(spans)} finding(s) across {len({s.entity_type for s in spans})} entit(ies).")
    return 0


def cmd_redact(args: argparse.Namespace) -> int:
    pipeline = Pipeline(policy=_policy(args))
    text = _read_text(args.file, args.text)
    result = pipeline.redact(text)
    if args.output:
        Path(args.output).write_text(result.text, encoding="utf-8")
        print(f"Wrote {args.output} ({result.stats.spans} spans, {result.stats.chars_masked} chars)")
    else:
        print(result.text)
    if args.report:
        print(json.dumps(result.stats.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    pipeline = Pipeline(policy=_policy(args))
    print(pipeline.restore(_read_text(args.file, args.text)))
    return 0


def cmd_redact_csv(args: argparse.Namespace) -> int:
    from .structured import redact_csv

    pipeline = Pipeline(policy=_policy(args))
    fields = args.columns.split(",") if args.columns else None
    text, stats = redact_csv(args.file, pipeline=pipeline, output=args.output, fields=fields)
    if not args.output:
        print(text)
    if args.report:
        print(json.dumps(stats.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
    return 0


def cmd_redact_image(args: argparse.Namespace) -> int:
    from .image import redact_image

    pipeline = Pipeline(policy=_policy(args))
    output = args.output or str(Path(args.file).with_suffix(".redacted.png"))
    result = redact_image(args.file, pipeline=pipeline, output=output, padding=args.padding)
    print(
        f"Redacted {result.boxes} region(s) in {output} "
        f"({result.stats.spans} finding(s), engine {result.engine})"
    )
    if args.report:
        print(json.dumps(result.stats.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from .analyzer.countries import normalise_countries
    from .proxy.server import ProxyConfig, serve

    config = ProxyConfig(
        host=args.host,
        port=args.port,
        countries=tuple(normalise_countries(args.countries)),
        threshold=args.threshold,
        openai_base=args.openai_base,
        anthropic_base=args.anthropic_base,
        auth_as_x_api_key=getattr(args, "auth_as_x_api_key", False),
        enabled=not args.disabled,
        pdpa_sensitive=not args.no_pdpa,
        db_path=args.db,
        restore_tools=args.restore_tools,
    )
    serve(config)
    return 0


def cmd_vault(args: argparse.Namespace) -> int:
    """Inspect or convert a persistent vault file."""
    import sqlite3

    path = Path(args.path).expanduser()
    if not path.is_file():
        print(f"no vault at {path}", file=sys.stderr)
        return 2
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(mappings)")}
        rows = conn.execute("SELECT COUNT(*) FROM mappings").fetchone()[0] if columns else 0
    finally:
        conn.close()
    legacy = "norm" in columns

    if args.action == "status":
        if legacy:
            print(
                f"{path}: tapisan 1.0.0 format, {rows} mapping(s).\n"
                "The lookup column holds the original values in plaintext.\n"
                f"Convert it with: tapisan vault migrate {path}"
            )
            return 1
        print(f"{path}: current format, {rows} mapping(s). No original value is stored in the clear.")
        return 0

    key_file = path.with_suffix(path.suffix + ".key")
    if not os.environ.get("TAPISAN_VAULT_KEY") and not key_file.exists():
        print(
            f"no key for {path}: set TAPISAN_VAULT_KEY or put the key file at {key_file}",
            file=sys.stderr,
        )
        return 2
    from .anonymizer import SqliteVault, VaultKeyError

    try:
        vault = SqliteVault(path)
    except VaultKeyError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        if legacy:
            print(
                f"{path}: migrated {vault.migrated} mapping(s). "
                "The plaintext lookup column is gone and the file was rebuilt."
            )
        elif not vault.deduplicated:
            print(f"{path}: already in the current format; nothing to do.")
        if vault.deduplicated:
            print(
                f"{path}: removed {vault.deduplicated} mapping(s) whose token already "
                "belonged to another value; those values get a new token when next seen."
            )
    finally:
        vault.close()
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    store = StatsStore(args.db) if args.db else default_store()
    summary = store.summary(args.hours)
    if args.json:
        print(json.dumps(summary, indent=2))
        return 0
    totals = summary["totals"]
    print(f"TAPISAN: last {summary['window_hours']}h")
    print(f"  requests          {totals['requests']}")
    print(f"  sensitive spans   {totals['spans']}")
    print(f"  protected chars   {totals['protected_chars']:,} ({totals['protection_pct']}%)")
    print(f"  residual chars    {totals['residual_chars']:,} (leak {totals['leak_pct']}%)")
    print(f"  tokens avoided    ~{totals['tokens_masked_est']:,}")
    print(f"  avg overhead      {totals['latency_ms_avg']} ms")
    if summary["by_entity"]:
        print("\n  Top entities:")
        for row in summary["by_entity"][:8]:
            print(f"    {row['entity_type']:<24} {row['count']}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    store = StatsStore(args.db) if args.db else default_store()
    now = datetime.now(UTC)
    total_spans = 0
    for index in range(args.count):
        country, text = _SAMPLES[index % len(_SAMPLES)]
        pipeline = Pipeline(policy=Policy(countries=[country]))
        result = pipeline.redact(text)
        total_spans += result.stats.spans
        ts = (now - timedelta(minutes=17 * (args.count - index))).isoformat(timespec="seconds")
        store.record(
            host=_HOSTS[index % len(_HOSTS)],
            provider=_PROVIDERS[index % len(_PROVIDERS)],
            model="claude-sonnet-4-6" if index % 2 == 0 else "gpt-6.1",
            status=200,
            stream=index % 3 != 0,
            spans=result.stats.spans,
            by_entity=result.stats.by_entity,
            by_country=result.stats.by_country,
            chars_in=result.stats.chars_in,
            chars_out=result.stats.chars_out,
            chars_masked=result.stats.chars_masked,
            residual_spans=result.stats.residual_spans,
            residual_chars=result.stats.residual_chars,
            latency_ms=round(3.0 + (index % 7) * 1.7, 1),
            ts=ts,
        )
    summary = store.summary(24)
    print(
        f"Demo traffic recorded: {args.count} events, {total_spans} spans, "
        f"{summary['totals']['protected_chars']:,} protected chars."
    )
    print("Dashboard: run `tapisan serve` and open http://127.0.0.1:8787/")
    return 0


def cmd_entities(args: argparse.Namespace) -> int:
    pipeline = Pipeline(policy=_policy(args))
    entities = pipeline.analyzer.available_entities()
    if args.json:
        print(json.dumps(entities, indent=2))
        return 0
    for name, meta in entities.items():
        print(f"{name:<24} {meta['country']:<8} {meta['category']:<16} {meta['sensitivity']}")
    print(f"\n{len(entities)} entity types, {len(pipeline.policy.countries)} country pack(s).")
    return 0


def cmd_install(args: argparse.Namespace) -> int:
    pkg = Path(__file__).resolve().parent
    repo_root = pkg.parent.parent
    integrations = repo_root / "integrations"
    if not integrations.is_dir():
        # Installed from a wheel: integration assets are force-included under
        # tapisan/_assets/integrations.
        integrations = pkg / "_assets" / "integrations"
    source = {
        "hermes": integrations / "hermes" / "tapisan_plugin",
        "claude-code": integrations / "claude-code",
        "codex": integrations / "codex",
    }[args.target]
    if not source.exists():
        print(f"integration source missing: {source}", file=sys.stderr)
        return 1
    targets = {
        "hermes": Path.home() / ".hermes" / "plugins" / "tapisan",
        "claude-code": Path.home() / ".claude" / "plugins" / "tapisan",
        "codex": Path.home() / ".codex" / "tapisan",
    }
    destination = Path(args.path) if args.path else targets[args.target]
    if not args.apply:
        print(f"Would install {args.target} integration:\n  {source}\n  -> {destination}")
        print("Re-run with --apply to copy the files.")
        return 0
    # Never destroy a directory the user pointed us at. Overwriting is opt-in,
    # and the default integration path is only replaced when it is ours.
    if destination.exists():
        contents = list(destination.iterdir())
        owned = (destination / "plugin.yaml").exists() or (destination / ".claude-plugin").exists() \
            or (destination / "tapisan.config.toml").exists()
        if contents and not (args.force and owned):
            print(f"refusing to overwrite {destination}: it already exists and is not empty", file=sys.stderr)
            print("move it aside, or re-run with --force to replace a previous TAPISAN install", file=sys.stderr)
            return 1
        if contents and args.force and owned:
            shutil.rmtree(destination)
    shutil.copytree(source, destination,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"))
    vendor = destination / "_vendor"
    vendor.mkdir(exist_ok=True)
    core = repo_root / "src" / "tapisan"
    if not core.is_dir():
        core = pkg
    shutil.copytree(core, vendor / "tapisan", ignore=shutil.ignore_patterns("_assets", "__pycache__"))
    print(f"Installed {args.target} integration to {destination}")
    print(f"Vendored tapisan core into {vendor / 'tapisan'}")
    if args.target == "hermes":
        print("Next: hermes plugins enable tapisan")
    elif args.target == "claude-code":
        print("Next: claude --plugin-dir " + shlex.quote(str(destination)))
    else:
        # The profile is in `destination`: the default one, or wherever --path put it.
        profile = shlex.quote(str(destination / "tapisan.config.toml")) if args.path \
            else "~/.codex/tapisan/tapisan.config.toml"
        print(f"Next: mkdir -p ~/.codex && cp {profile} ~/.codex/tapisan.config.toml")
        print("Then start the proxy and run `codex -p tapisan` (see integrations/codex/README.md).")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tapisan", description="Local-first PII firewall for AI agents")
    parser.add_argument("--version", action="version", version=f"tapisan {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--countries", default=os.environ.get("TAPISAN_COUNTRIES", "MY"), help="comma-separated pack codes (MY,SG,US,all)")
        p.add_argument("--threshold", type=float, default=0.5, help="minimum confidence (0-1)")
        p.add_argument("--no-pdpa", action="store_true", help="disable PDPA sensitive-attribute detectors")

    p_scan = sub.add_parser("scan", help="list sensitive entities in text")
    p_scan.add_argument("file", nargs="?")
    p_scan.add_argument("--text")
    p_scan.add_argument("--json", action="store_true")
    common(p_scan)
    p_scan.set_defaults(func=cmd_scan)

    p_redact = sub.add_parser("redact", help="write redacted text")
    p_redact.add_argument("file", nargs="?")
    p_redact.add_argument("--text")
    p_redact.add_argument("-o", "--output")
    p_redact.add_argument("--report", action="store_true")
    common(p_redact)
    p_redact.set_defaults(func=cmd_redact)

    p_restore = sub.add_parser("restore", help="restore surrogates from stdin")
    p_restore.add_argument("file", nargs="?")
    p_restore.add_argument("--text")
    common(p_restore)
    p_restore.set_defaults(func=cmd_restore)

    p_csv = sub.add_parser("redact-csv", help="redact a CSV file")
    p_csv.add_argument("file")
    p_csv.add_argument("-o", "--output")
    p_csv.add_argument("--columns", help="comma-separated column names (default: all strings)")
    p_csv.add_argument("--report", action="store_true")
    common(p_csv)
    p_csv.set_defaults(func=cmd_redact_csv)

    p_img = sub.add_parser("redact-image", help="OCR an image and paint over personal data")
    p_img.add_argument("file")
    p_img.add_argument("-o", "--output")
    p_img.add_argument("--padding", type=int, default=3)
    p_img.add_argument("--report", action="store_true")
    common(p_img)
    p_img.set_defaults(func=cmd_redact_image)

    p_serve = sub.add_parser("serve", help="run the local proxy and dashboard")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=int(os.environ.get("TAPISAN_PORT", "8787")))
    p_serve.add_argument("--openai-base", default="https://api.openai.com")
    p_serve.add_argument("--auth-as-x-api-key", action="store_true",
                         help="copy an Authorization bearer to x-api-key upstream (gateways that require it)")
    p_serve.add_argument("--anthropic-base", default="https://api.anthropic.com")
    p_serve.add_argument("--db", default=os.environ.get("TAPISAN_DB"))
    p_serve.add_argument("--disabled", action="store_true")
    p_serve.add_argument(
        "--restore-tools",
        default=None,
        help="tools whose arguments may receive real values: comma-separated names or globs, "
        "'default', '*' or 'none' (default: TAPISAN_RESTORE_TOOLS, else the built-in file tools)",
    )
    common(p_serve)
    p_serve.set_defaults(func=cmd_serve)

    p_stats = sub.add_parser("stats", help="terminal summary of recorded traffic")
    p_stats.add_argument("--hours", type=int, default=24)
    p_stats.add_argument("--db", default=os.environ.get("TAPISAN_DB"))
    p_stats.add_argument("--json", action="store_true")
    p_stats.set_defaults(func=cmd_stats)

    p_demo = sub.add_parser("demo", help="populate the dashboard with realistic sample traffic")
    p_demo.add_argument("--count", type=int, default=14)
    p_demo.add_argument("--db", default=os.environ.get("TAPISAN_DB"))
    p_demo.set_defaults(func=cmd_demo)

    p_entities = sub.add_parser("entities", help="list supported entity types")
    p_entities.add_argument("--json", action="store_true")
    common(p_entities)
    p_entities.set_defaults(func=cmd_entities)

    p_vault = sub.add_parser("vault", help="inspect or migrate a persistent vault file")
    p_vault.add_argument("action", choices=["status", "migrate"])
    p_vault.add_argument("path")
    p_vault.set_defaults(func=cmd_vault)

    p_install = sub.add_parser("install", help="install an agent integration")
    p_install.add_argument("target", choices=["hermes", "claude-code", "codex"])
    p_install.add_argument("--path")
    p_install.add_argument("--apply", action="store_true")
    p_install.add_argument("--force", action="store_true",
                           help="replace an existing TAPISAN install in the destination")
    p_install.set_defaults(func=cmd_install)

    return parser


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0
    except Exception as exc:  # noqa: BLE001  # CLI boundary converts command errors to exit status 1.
        print(f"tapisan: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
