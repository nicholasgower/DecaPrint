"""Offline command line control for plugin bisect diagnostic mode."""

from __future__ import annotations

import logging

import click

from octoprint.cli import (
    OctoPrintContext,
    get_ctx_obj_option,
    init_settings_for_cli,
    standard_options,
)
from octoprint.plugin_bisect import (
    BisectEngine,
    BisectError,
    CorruptStateError,
)
from octoprint.plugin_bisect.lock import server_is_running
from octoprint.plugin_bisect.state import (
    OUTCOME_CULPRIT,
    OUTCOME_INCONCLUSIVE,
    ROUND_CONFIRMATION,
    current_round,
)

click.disable_unicode_literals_warning = True


def _init_ctx(ctx):
    if ctx.obj is None:
        ctx.obj = OctoPrintContext()
    logging.basicConfig(
        level=(
            logging.DEBUG if get_ctx_obj_option(ctx, "verbosity", 0) > 0 else logging.WARN
        )
    )
    init_settings_for_cli(ctx)
    return ctx.obj.settings


def _fail(ctx, message):
    click.echo(message, err=True)
    ctx.exit(1)


def _require_server_stopped(ctx, settings):
    if server_is_running(settings):
        _fail(
            ctx,
            "OctoPrint appears to be running for this basedir. Stop OctoPrint "
            "before using plugin-bisect (the server holds a runtime lock and/or "
            "is reachable at the configured address).",
        )


def _plugin_label(suspects_by_id, plugin_id):
    suspect = suspects_by_id.get(plugin_id) or {
        "id": plugin_id,
        "name": plugin_id,
        "version": None,
    }
    label = f"{suspect['id']} ({suspect.get('name') or suspect['id']}"
    if suspect.get("version"):
        label += f", {suspect['version']}"
    label += ")"
    return label


def _print_plugin_lines(header, suspects_by_id, ids):
    click.echo(f"{header} ({len(ids)}):")
    if not ids:
        click.echo("  (none)")
        return
    for plugin_id in ids:
        click.echo(f"  - {_plugin_label(suspects_by_id, plugin_id)}")


def _print_round(session, round_data, prefix="Current round"):
    suspects_by_id = {entry["id"]: entry for entry in session.get("suspects") or []}
    kind = round_data.get("kind")
    kind_label = "confirmation" if kind == ROUND_CONFIRMATION else "split"
    click.echo(f"{prefix} {round_data['id']} ({kind_label})")
    _print_plugin_lines(
        "  Disabled for this test", suspects_by_id, round_data.get("disabled") or []
    )
    _print_plugin_lines(
        "  Enabled suspects for this test",
        suspects_by_id,
        round_data.get("enabled") or [],
    )
    if kind == ROUND_CONFIRMATION:
        click.echo(
            "  All other originally enabled third-party plugins are re-enabled for this confirmation round."
        )
    else:
        click.echo("  All other originally enabled third-party plugins stay enabled.")


def _print_report_summary(summary):
    if not summary:
        return
    click.echo(
        f"Last report: outcome={summary.get('outcome')} "
        f"finished_at={summary.get('finished_at')}"
    )
    culprit = summary.get("culprit")
    if culprit:
        version = f" {culprit.get('version')}" if culprit.get("version") else ""
        click.echo(f"  Culprit: {culprit.get('id')} ({culprit.get('name')}){version}")
    if summary.get("inconclusive_reason"):
        click.echo(f"  Reason: {summary.get('inconclusive_reason')}")
    click.echo(
        f"  Rounds: {summary.get('rounds_count')}  "
        f"Suspects: {summary.get('suspects_count')}  "
        f"Restored: {summary.get('restored')}"
    )
    if summary.get("filename"):
        click.echo(f"  File: {summary.get('filename')}")


def _print_next_step(status):
    session = status.get("session")
    if not session:
        click.echo("Next step: start a session with 'octoprint plugin-bisect start'.")
        return
    if session.get("tainted"):
        click.echo(
            "Next step: abort the tainted session to restore the original "
            "plugins._disabled snapshot, then restart OctoPrint: "
            "'octoprint plugin-bisect abort'."
        )
        return
    validity = status.get("validity") or {}
    reason = validity.get("invalid_reason")
    if reason == "safe_mode":
        click.echo(
            "Next step: restart OctoPrint normally (without safe mode), or abort "
            "the session with 'octoprint plugin-bisect abort'."
        )
    elif reason == "incomplete_startup":
        click.echo(
            "Next step: the last startup did not complete normally. Restart "
            "OctoPrint normally, or abort the session with "
            "'octoprint plugin-bisect abort'."
        )
    elif reason == "not_started":
        click.echo(
            "Next step: start OctoPrint, reproduce the problem, stop OctoPrint, "
            "then record the result with 'octoprint plugin-bisect result good' "
            "or 'octoprint plugin-bisect result bad'."
        )
    elif reason == "already_recorded":
        click.echo(
            "Next step: run 'octoprint plugin-bisect status' to inspect the session."
        )
    else:
        click.echo(
            "Next step: reproduce the problem with OctoPrint running, stop "
            "OctoPrint, then record the result with "
            "'octoprint plugin-bisect result good' or 'result bad'."
        )


@click.group()
@standard_options()
@click.pass_context
def cli(ctx):
    """Diagnose problems caused by third-party plugins by disabling half per round."""
    pass


@cli.command(name="start")
@standard_options()
@click.pass_context
def start_command(ctx):
    """Start a plugin bisect session (OctoPrint must be stopped)."""

    settings = _init_ctx(ctx)
    _require_server_stopped(ctx, settings)
    engine = BisectEngine(settings)
    safe_mode = "flag" if get_ctx_obj_option(ctx, "safe_mode", False) else None
    try:
        session = engine.start_session(safe_mode=safe_mode)
    except CorruptStateError as exc:
        _fail(
            ctx,
            f"{exc}\nThe session file is corrupt. Run 'octoprint plugin-bisect abort' to discard it.",
        )
    except BisectError as exc:
        _fail(ctx, str(exc))

    round_data = current_round(session)
    click.echo(f"Plugin bisect session {session['session_id']} started.")
    click.echo(
        f"Eligible third-party plugins: {len(session['suspects'])}. "
        f"Original plugins._disabled snapshot saved ({len(session['original_disabled'])} entries); "
        "config is not modified by normal rounds."
    )
    _print_round(session, round_data)
    click.echo(
        "Next steps:\n"
        "  1. Start OctoPrint.\n"
        "  2. Reproduce the problem.\n"
        "  3. Stop OctoPrint.\n"
        "  4. Run 'octoprint plugin-bisect result good' if the problem is gone, "
        "'octoprint plugin-bisect result bad' if it still occurs."
    )


@cli.command(name="status")
@standard_options()
@click.pass_context
def status_command(ctx):
    """Show the active session, boot validity, drift state and last report."""

    settings = _init_ctx(ctx)
    _require_server_stopped(ctx, settings)
    engine = BisectEngine(settings)
    try:
        status = engine.get_status()
    except CorruptStateError as exc:
        _fail(
            ctx,
            f"{exc}\nThe session file is corrupt. Run 'octoprint plugin-bisect abort' to discard it.",
        )

    summary = status.get("last_report")
    if not status.get("active"):
        click.echo("No active plugin bisect session.")
        if summary:
            _print_report_summary(summary)
        _print_next_step(status)
        return

    session = status["session"]
    round_data = status.get("current_round")
    click.echo(f"Plugin bisect session {session['session_id']} active.")
    click.echo(
        f"Created at {session.get('created_at')}; suspects: {len(session.get('suspects') or [])}; "
        f"original disabled snapshot: {len(session.get('original_disabled') or [])} entries."
    )
    if round_data:
        _print_round(session, round_data)
        boot = round_data.get("boot")
        if boot:
            click.echo(
                f"Boot record: round {boot.get('round_id')} started {boot.get('started_at')}, "
                f"completed={boot.get('completed')}, safe_mode={boot.get('safe_mode')}"
                + (
                    f" ({boot.get('safe_mode_reason')})"
                    if boot.get("safe_mode_reason")
                    else ""
                )
            )
        else:
            click.echo("Boot record: none (the round has not been booted yet).")
    validity = status.get("validity") or {}
    if validity.get("valid"):
        click.echo("Round validity: valid.")
    else:
        click.echo(
            "Round validity: INVALID (" + ", ".join(validity.get("reasons") or []) + ")."
        )
    if status.get("tainted"):
        click.echo(
            f"Session is tainted: {status.get('taint_reason')} "
            f"{status.get('taint_details') or ''}".strip()
        )
    safe_reason = status.get("safe_mode_evidence")
    if safe_reason:
        click.echo(f"Safe mode evidence: {safe_reason}")

    current_round_data = session.get("rounds") and session["rounds"][-1]
    if current_round_data:
        click.echo(
            f"Round {current_round_data['id']} of {len(session.get('rounds') or [])} "
            f"has result: {current_round_data.get('result')}"
        )
    if summary:
        _print_report_summary(summary)
    _print_next_step(status)


@cli.command(name="result")
@standard_options()
@click.argument("result", type=click.Choice(["good", "bad"]))
@click.pass_context
def result_command(ctx, result):
    """Record the outcome of testing the current round (good = problem gone)."""

    settings = _init_ctx(ctx)
    _require_server_stopped(ctx, settings)
    engine = BisectEngine(settings)
    try:
        outcome = engine.record_result(result)
    except CorruptStateError as exc:
        _fail(
            ctx,
            f"{exc}\nThe session file is corrupt. Run 'octoprint plugin-bisect abort' to discard it.",
        )
    except BisectError as exc:
        _fail(ctx, str(exc))

    if outcome.get("finished"):
        result_outcome = outcome.get("outcome")
        if result_outcome == OUTCOME_CULPRIT:
            culprit = outcome.get("culprit")
            version = (
                f" {culprit.get('version')}" if culprit and culprit.get("version") else ""
            )
            click.echo(
                f"Verdict: culprit is {culprit.get('id')} "
                f"({culprit.get('name')}){version}."
            )
        elif result_outcome == OUTCOME_INCONCLUSIVE:
            click.echo(
                "Verdict: inconclusive (no single third-party culprit or "
                "inconsistent answers, e.g. interacting plugins)."
            )
        click.echo(
            f"Auto-restore: the session file was cleared and the original plugin set "
            f"will be active after restart (restored={outcome.get('restored')})."
        )
        if outcome.get("report_filename"):
            click.echo(f"Report saved as {outcome['report_filename']}.")
        click.echo("Next step: start OctoPrint normally with the original plugin set.")
        return

    session = outcome["session"]
    round_data = outcome["round"]
    click.echo("Result recorded.")
    _print_round(session, round_data, prefix="Next round")
    click.echo(
        "Next steps:\n"
        "  1. Start OctoPrint.\n"
        "  2. Reproduce the problem.\n"
        "  3. Stop OctoPrint.\n"
        "  4. Run 'octoprint plugin-bisect result good' if the problem is gone, "
        "'octoprint plugin-bisect result bad' if it still occurs."
    )


@cli.command(name="abort")
@standard_options()
@click.pass_context
def abort_command(ctx):
    """End the active session, restoring the original plugins._disabled snapshot."""

    settings = _init_ctx(ctx)
    _require_server_stopped(ctx, settings)
    engine = BisectEngine(settings)
    try:
        outcome = engine.abort_session()
    except CorruptStateError as exc:
        engine.drop_session_file()
        click.echo(
            f"Warning: {exc}\nThe corrupt session file was removed. Config "
            "plugins._disabled was not modified by normal bisect rounds, but "
            "check it manually if the session had been tainted.",
            err=True,
        )
        click.echo("Next step: start OctoPrint normally.")
        return
    except BisectError as exc:
        _fail(ctx, str(exc))

    if outcome.get("drifted"):
        click.echo(
            "Session aborted. The session-start plugins._disabled snapshot was "
            f"restored to config (restored={outcome.get('restored')})."
        )
    else:
        click.echo(
            "Session aborted. Original plugins._disabled config was untouched "
            f"(restored={outcome.get('restored')})."
        )
    if outcome.get("report_filename"):
        click.echo(f"Aborted report saved as {outcome['report_filename']}.")
    click.echo("Next step: start OctoPrint normally with the original plugin set.")
