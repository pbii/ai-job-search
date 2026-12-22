"""Command-line entry point for ``jobsearch``."""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

from dataclasses import dataclass

from . import __version__, deterministic, doctor, finalize, history, ui
from .agent import Agent, PORTAL_ALLOWED_TOOLS, ToolRecord
from .commands import AGENT_COMMANDS
from .config import default_config_path, load as load_config, write_default_config
from .errors import CriticalToolError, JobSearchError
from .finalize import FinalizeResult
from .prompts import build_prompts
from .provider import OpenAICompatibleProvider, ProviderError
from .repo import find_root
from .security import SecurityPolicy


def _add_repo_options(parser: argparse.ArgumentParser) -> None:
    """Allow --root/--config after the command without clobbering the parent value."""
    parser.add_argument(
        "--root", default=argparse.SUPPRESS, help="root repo ai-job-search (default: auto-detect)"
    )
    parser.add_argument("--config", default=argparse.SUPPRESS, help="path config TOML")


def _add_agent_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--yes",
        action="store_true",
        default=argparse.SUPPRESS,
        help="setujui otomatis permintaan tool (deny tetap berlaku)",
    )
    parser.add_argument(
        "--max-steps", type=int, default=argparse.SUPPRESS, help="batas langkah agent"
    )
    parser.add_argument("--model", default=argparse.SUPPRESS, help="override model LLM")
    parser.add_argument(
        "--verbose", action="store_true", default=argparse.SUPPRESS, help="tampilkan progres"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jobsearch",
        description="CLI Python untuk framework AI Job Search.",
        epilog=(
            "Global option --root/--config boleh ditulis sebelum atau sesudah "
            "command, mis. `jobsearch --root . report` atau "
            "`jobsearch report --root .`."
        ),
    )
    parser.add_argument("--root", help="root repo ai-job-search (default: auto-detect)")
    parser.add_argument("--config", help="path config TOML")
    parser.add_argument("--yes", action="store_true", help="setujui otomatis permintaan tool (deny tetap berlaku)")
    parser.add_argument("--max-steps", type=int, default=40, help="batas langkah agent (default 40)")
    parser.add_argument("--model", help="override model LLM")
    parser.add_argument("--verbose", action="store_true", help="tampilkan progres agent/tool")
    parser.add_argument("--version", action="version", version=f"jobsearch {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    for name, spec in AGENT_COMMANDS.items():
        agent_parser = sub.add_parser(name, help=spec.help)
        _add_repo_options(agent_parser)
        _add_agent_options(agent_parser)
        if name == "reset":
            agent_parser.add_argument(
                "--confirm",
                help="konfirmasi literal RESET untuk reset non-interaktif",
            )

    doctor_parser = sub.add_parser("doctor", help="cek dependensi dan konfigurasi")
    _add_repo_options(doctor_parser)

    report_parser = sub.add_parser("report", help="buat dashboard HTML (tanpa LLM)")
    _add_repo_options(report_parser)

    salary_parser = sub.add_parser("salary", help="cari benchmark gaji (tanpa LLM)")
    _add_repo_options(salary_parser)

    verify = sub.add_parser("verify", help="verifikasi PDF CV/cover letter (tanpa LLM)")
    _add_repo_options(verify)
    verify.add_argument("pdf", nargs="?", help="file PDF yang diverifikasi")

    ingest_cmd = sub.add_parser("ingest-html", help="impor halaman HTML lowongan lokal (tanpa LLM)")
    _add_repo_options(ingest_cmd)
    ingest_cmd.add_argument("html_file", help="path ke file HTML lowongan")
    ingest_cmd.add_argument("--url", help="URL lowongan (opsional jika HTML memuat canonical/og:url)")

    forget_cmd = sub.add_parser(
        "forget",
        help="hapus satu riwayat lowongan dari seen_jobs dan arsip lokal (melindungi tracker)",
    )
    _add_repo_options(forget_cmd)
    forget_cmd.add_argument("target", help="URL atau key lowongan di seen_jobs.json")

    init = sub.add_parser("init", help="buat file konfigurasi")
    _add_repo_options(init)
    _add_agent_options(init)
    init.add_argument("--base-url", help="base URL OpenAI-compatible")
    init.add_argument("--search-provider", help="provider web search")
    init.add_argument("--force", action="store_true", help="timpa config yang ada")

    portal = sub.add_parser("portal", help="jalankan portal web lokal")
    portal.add_argument("--host", help="host portal (default: JOBSEARCH_PORTAL_HOST atau 127.0.0.1)")
    portal.add_argument("--port", type=int, help="port portal (default: JOBSEARCH_PORTAL_PORT atau 8000)")

    return parser


def cmd_init(args: argparse.Namespace) -> int:
    path = Path(args.config).expanduser() if args.config else default_config_path()
    if path.exists() and not args.force:
        if not ui.confirm(f"{path} sudah ada. Timpa?", default=False):
            ui.info("Dibatalkan.")
            return 0
    base_url = args.base_url or ui.ask("Base URL LLM", "https://api.openai.com/v1")
    model = args.model or ui.ask("Model LLM", "gpt-4o-mini")
    provider = args.search_provider or ui.ask("Search provider", "duckduckgo")
    cfg = write_default_config(
        path,
        base_url=base_url,
        model=model,
        search_provider=provider,
    )
    ui.success(f"Config ditulis: {cfg.path}")
    ui.info(f"Set API key: export {cfg.llm.api_key_env}=...")
    ui.info("Cek semuanya: jobsearch doctor")
    return 0


def cmd_portal(args: argparse.Namespace) -> int:
    try:
        from portal.errors import PortalPasswordError
        from portal.server import PortalError, serve
    except ModuleNotFoundError as exc:
        raise JobSearchError(
            "Paket portal tidak ditemukan.",
            hint="python -m pip install -r portal/requirements.txt",
        ) from exc
    try:
        serve(host=args.host, port=args.port)
    except PortalPasswordError as exc:
        raise JobSearchError(
            str(exc),
            hint="Set JOBSEARCH_PORTAL_PASSWORD sebelum menjalankan portal.",
        ) from exc
    except PortalError as exc:
        raise JobSearchError(
            str(exc),
            hint="python -m pip install -r portal/requirements.txt",
        ) from exc
    return 0


@dataclass
class CommandExecution:
    exit_code: int
    text: str
    finalizer: FinalizeResult | None
    tool_history: list[ToolRecord]


PORTAL_AGENT_TOOLS = tuple(sorted(PORTAL_ALLOWED_TOOLS))

def execute_agent_command(
    name: str,
    extra: list[str],
    args: argparse.Namespace,
    root: Path,
    *,
    log=None,
    interactive: bool | None = None,
    portal_mode: bool = False,
) -> CommandExecution:
    """Run the CLI workflow and return its structured result.

    ``run_agent_command`` is the thin printing wrapper; the portal calls this
    directly so background jobs share the exact CLI + finalizer path.
    """
    emit = log or (lambda message: None)
    cfg = load_config(getattr(args, "config", None))
    model = getattr(args, "model", None)
    if model:
        cfg.llm.model = model
    if not cfg.api_key():
        raise ProviderError(
            f"API key kosong: set environment variable {cfg.llm.api_key_env}",
            hint="Jalankan `jobsearch init` lalu export API key sebelum command LLM.",
        )
    provider = OpenAICompatibleProvider(cfg)
    security = SecurityPolicy(root)
    scratchpad = Path(tempfile.mkdtemp(prefix="jobsearch-run-"))
    outcome_before = finalize.snapshot_outcomes(root) if name == "outcome" else None
    effective_interactive = sys.stdin.isatty() if interactive is None else bool(interactive)
    try:
        system, user = build_prompts(
            root,
            name,
            " ".join(extra).strip(),
            scratchpad,
            interactive=effective_interactive,
            portal_mode=portal_mode,
        )
        verbose = bool(getattr(args, "verbose", False))
        allowed_tools = list(PORTAL_AGENT_TOOLS) if portal_mode else None
        deny_write_globs: tuple[str, ...] = ()
        if not portal_mode and name == "gmail-sync" and not effective_interactive:
            allowed_tools = [
                "Read",
                "Glob",
                "Grep",
                "Write",
                "GmailLabels",
                "GmailSearch",
                "GmailGet",
            ]
            deny_write_globs = (
                "job_search_tracker.csv",
                "documents/applications/*/outcome.md",
                "documents/applications/**/outcome.md",
                "gmail_sync/state.json",
            )
        agent = Agent(
            root=root,
            config=cfg,
            provider=provider,
            security=security,
            scratchpad=scratchpad,
            max_steps=max(1, int(getattr(args, "max_steps", 40) or 40)),
            allowed_tools=allowed_tools,
            deny_write_globs=deny_write_globs,
            interactive=effective_interactive,
            auto_approve=False if portal_mode else bool(getattr(args, "yes", False)),
            portal_mode=portal_mode,
            verbose=verbose,
            log=log,
        )
        emit(f"/{name} mulai; model={cfg.llm.model}")
        result = agent.run(system, user)
        if not result.ok:
            if result.text:
                emit(result.text)
            return CommandExecution(1, result.text, None, list(getattr(agent, "tool_history", [])))
        if name in finalize.FINALIZERS:
            try:
                summary = finalize.finalize_command(
                    name,
                    agent,
                    root,
                    cfg,
                    extra=extra,
                    outcome_before=outcome_before,
                )
            except JobSearchError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise CriticalToolError(f"finalizer {name} gagal: {exc}") from exc
            if result.text:
                emit(result.text)
            emit(f"[state] {summary.summary}")
            return CommandExecution(0, result.text, summary, list(getattr(agent, "tool_history", [])))
        if result.text:
            emit(result.text)
        return CommandExecution(0, result.text, None, list(getattr(agent, "tool_history", [])))
    finally:
        shutil.rmtree(scratchpad, ignore_errors=True)


def run_agent_command(
    name: str,
    extra: list[str],
    args: argparse.Namespace,
    root: Path,
) -> int:
    execution = execute_agent_command(name, extra, args, root)
    if execution.text:
        print(execution.text)
    if execution.finalizer is not None:
        ui.info(f"[state] {execution.finalizer.summary}")
    return execution.exit_code


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        args, extra = parser.parse_known_args(arguments)
    except SystemExit as exc:  # argparse already printed help/usage
        return int(exc.code or 0)

    try:
        if args.command == "doctor":
            return doctor.run(root=args.root, config_path=args.config)
        if args.command == "init":
            return cmd_init(args)
        if args.command == "portal":
            return cmd_portal(args)

        root = find_root(args.root)
        assert root is not None  # find_root raises unless required=False

        if args.command in AGENT_COMMANDS:
            command_extra = list(extra)
            if args.command == "reset":
                confirmation = getattr(args, "confirm", None)
                if confirmation is not None:
                    if confirmation != "RESET":
                        ui.error("Konfirmasi reset harus literal RESET.")
                        return 2
                    command_extra.extend(["--confirm", "RESET"])
            return run_agent_command(args.command, command_extra, args, root)
        if args.command == "report":
            return deterministic.report(root, extra)
        if args.command == "verify":
            if not args.pdf:
                ui.error("PDF wajib diisi: jobsearch verify <file.pdf> [opsi verify_pdf]")
                return 2
            return deterministic.verify(root, args.pdf, extra)
        if args.command == "salary":
            return deterministic.salary(root, extra)
        if args.command == "ingest-html":
            result = deterministic.ingest_html(root, args.html_file, url=args.url)
            if result.added:
                ui.success(
                    f"ingest-html: tersimpan {result.key} ({result.title}) "
                    f"[{result.guard_verdict}]"
                )
            elif result.updated:
                ui.success(
                    f"ingest-html: diperbarui {result.key} ({result.title}) -> status new "
                    f"[{result.guard_verdict}]"
                )
            elif result.already_applied:
                ui.info(f"ingest-html: dilewati (sudah ada di tracker): {result.key}")
            else:
                ui.info(f"ingest-html: dilewati (duplikat di seen_jobs.json): {result.key}")
            return 0
        if args.command == "forget":
            out = history.forget_job_history(root, args.target)
            ui.success(out["message"])
            return 0

        ui.error(f"command tidak dikenal: {args.command}")
        return 2
    except JobSearchError as exc:
        ui.error(str(exc))
        if exc.hint:
            ui.info(f"Hint: {exc.hint}")
        return exc.exit_code
