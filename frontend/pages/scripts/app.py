import json
import re
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation

import pandas as pd
import streamlit as st

from api_client.audit import audit_logged
from frontend.email_utils import parse_recipients
from frontend.st_utils import get_backend_api_client, initialize_st_page


initialize_st_page(
    title="Scripts",
    layout="wide",
    show_readme=False,
)

backend_api_client = get_backend_api_client()

if "scripts_history_expanded" not in st.session_state:
    st.session_state.scripts_history_expanded = False

if "scripts_edit_target" not in st.session_state:
    st.session_state.scripts_edit_target = None

if "scripts_active_jobs" not in st.session_state:
    st.session_state.scripts_active_jobs = {}


def get_scripts():
    try:
        return backend_api_client.scripts.list_scripts()
    except Exception as exc:
        st.error(f"Failed to fetch scripts: {exc}")
        return []


def get_configs():
    try:
        return backend_api_client.scripts.list_script_configs()
    except Exception as exc:
        st.error(f"Failed to fetch script configs: {exc}")
        return []


def format_script_label(script_name):
    return script_name.replace("_", " ")


def get_config_names(configs):
    return [config.get("config_name") for config in configs if config.get("config_name")]


def get_script_config_template(script_name):
    with audit_logged(False):
        try:
            template_response = backend_api_client.scripts.run_script({"script_name": script_name, "config": {}})
            if isinstance(template_response, dict) and template_response.get("status") == "requires_config":
                return template_response.get("config", {})
        except Exception as exc:
            st.warning(f"Failed to fetch config template from /scripts/run for {script_name}: {exc}")

        try:
            template = backend_api_client.scripts.get_script_config_template(script_name)
            if isinstance(template, dict) and template.get("status") == "requires_config":
                return template.get("config", {})
            return template if isinstance(template, dict) else {}
        except Exception as exc:
            st.warning(f"Failed to fetch config template for {script_name}: {exc}")
            return {}


def build_config_from_template(template):
    config = {}
    for field_name, field_info in template.items():
        if isinstance(field_info, dict) and "default" in field_info:
            config[field_name] = field_info.get("default")
        else:
            config[field_name] = field_info
    return config


def build_script_run_body(script_name):
    template = get_script_config_template(script_name)
    return {
        "script_name": script_name,
        "config": build_config_from_template(template),
    }, template


def make_script_config_name(schedule_name, script_name):
    name_source = schedule_name or script_name
    slug = re.sub(r"[^a-zA-Z0-9_]+", "_", name_source.strip().lower()).strip("_")
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{slug or script_name}_schedule_{timestamp}"


def build_saved_script_config(script_name, config):
    saved_config = dict(config)
    saved_config.setdefault("script_file_name", f"{script_name}.py")
    return saved_config


_TRAILING_PARENTHETICAL_RE = re.compile(r"\s*\(([^()]*)\)\s*:?\s*$")


def strip_trailing_parenthetical(prompt, explicit_options=None):
    """Drop a trailing '(...)' hint from a prompt"""
    match = _TRAILING_PARENTHETICAL_RE.search(prompt)
    if not match:
        return prompt
    if explicit_options:
        tokens = [token.strip() for token in match.group(1).split(",") if token.strip()]
        if not tokens or not all(token in explicit_options for token in tokens):
            return prompt
    label = prompt[:match.start()].rstrip()
    if prompt.rstrip().endswith(":"):
        label += ":"
    return label


def _coerce_for_compare(value, annotation):
    """Coerce a value to a comparable type based on the field's annotation."""
    annotation = (annotation or "").lower()
    text = str(value).strip()
    if "bool" in annotation:
        return text.lower() in ("true", "1", "yes", "on")
    if "decimal" in annotation or "float" in annotation:
        try:
            return Decimal(text)
        except (InvalidOperation, ValueError):
            return text.lower()
    if "int" in annotation:
        try:
            return int(Decimal(text))
        except (InvalidOperation, ValueError):
            return text.lower()
    return text.lower()


def is_field_visible(field_info, config_template, config, overrides=None):
    """Evaluate a field's visible_when conditions against the values chosen so far."""
    for other_field, allowed_values in (field_info.get("visible_when") or {}).items():
        if other_field in config:
            current = config[other_field]
        elif overrides and other_field in overrides:
            current = overrides[other_field]
        else:
            current = config_template.get(other_field, {}).get("default")
        annotation = config_template.get(other_field, {}).get("annotation", "")
        current_value = _coerce_for_compare(current, annotation)
        allowed = [_coerce_for_compare(v, annotation) for v in allowed_values]
        if current_value not in allowed:
            return False
    return True


def render_config_inputs(config_template, prefix="config", overrides=None):
    config = {}
    for field_name, field_info in config_template.items():
        if "prompt" not in field_info or field_info.get("show_on_dashboard") is False:
            continue

        persist_key = f"{prefix}_{field_name}__persist"
        if persist_key in st.session_state:
            default = st.session_state[persist_key]
        elif overrides and field_name in overrides:
            default = overrides.get(field_name)
        else:
            default = field_info.get("default")

        if not is_field_visible(field_info, config_template, config, overrides):
            config[field_name] = default
            continue
        annotation = field_info.get("annotation", "")
        prompt = field_info.get("prompt", field_name)

        input_type = field_info.get("input_type")
        explicit_options = field_info.get("options")

        if input_type == "multiselect" and explicit_options:
            if isinstance(default, (list, tuple)):
                default_list = [str(v).strip() for v in default]
            elif default:
                default_list = [v.strip() for v in str(default).split(",") if v.strip()]
            else:
                default_list = []
            selected = st.multiselect(
                strip_trailing_parenthetical(prompt, explicit_options),
                options=explicit_options,
                default=[v for v in default_list if v in explicit_options],
                key=f"{prefix}_{field_name}"
            )
            config[field_name] = ",".join(selected)
            st.session_state[persist_key] = config[field_name]
            continue

        if input_type == "select" and explicit_options:
            default_str = str(default) if default is not None else ""
            index = explicit_options.index(default_str) if default_str in explicit_options else 0
            config[field_name] = st.selectbox(
                strip_trailing_parenthetical(prompt, explicit_options),
                options=explicit_options,
                index=index,
                key=f"{prefix}_{field_name}"
            )
            st.session_state[persist_key] = config[field_name]
            continue

        if "int" in annotation:
            config[field_name] = st.number_input(
                prompt,
                value=int(default) if default is not None else 0,
                key=f"{prefix}_{field_name}"
            )
        elif input_type == "emails":
            config[field_name] = st.text_input(
                prompt,
                value=str(default) if default is not None else "",
                key=f"{prefix}_{field_name}",
                placeholder="alice@example.com, bob@example.com",
            )
        elif "str" in annotation:
            config[field_name] = st.text_input(
                prompt,
                value=str(default) if default is not None else "",
                key=f"{prefix}_{field_name}"
            )
        else:
            # fallback for unknown types
            config[field_name] = st.text_input(
                prompt,
                value=str(default) if default is not None else "",
                key=f"{prefix}_{field_name}"
            )
        st.session_state[persist_key] = config[field_name]
    return config


def api_email_configured():
    """True/False from the API, None if it couldn't be checked. Re-checked at most once a minute."""
    checked_at = st.session_state.get("_scripts_email_checked_at", 0)
    if time.time() - checked_at > 60:
        try:
            status = backend_api_client.scripts.get_script_notifications_status()
            st.session_state._scripts_email_configured = bool(status.get("email_configured"))
        except Exception:
            st.session_state._scripts_email_configured = None
        st.session_state._scripts_email_checked_at = time.time()
    return st.session_state.get("_scripts_email_configured")


def email_field_names(config_template):
    """Config fields that hold result-email recipients (input_type "emails")."""
    return [name for name, info in (config_template or {}).items()
            if isinstance(info, dict) and info.get("input_type") == "emails"]


def pop_email_recipients(config_template, config):
    """
    Take the result-email recipients out of the config; they are sent to the API separately.
    Returns (recipients, error_message); no recipients for scripts without an email field.
    """
    raw = ",".join(str(config.pop(name, None) or "") for name in email_field_names(config_template))
    recipients, invalid = parse_recipients(raw)
    if invalid:
        return recipients, f"Invalid email address(es): {', '.join(invalid)}"
    if recipients and api_email_configured() is False:
        return recipients, ("Email isn't configured on the API server. Set SMTP_HOST, SMTP_USERNAME and "
                            "SMTP_PASSWORD in the API's .env and restart it.")
    return recipients, None


def format_api_error(exc):
    """Readable text for an API error: the server's detail message rather than the exception repr."""
    message = getattr(exc, "message", None)
    if isinstance(message, str) and message:
        return message
    if message:
        return json.dumps(message, default=str)
    return str(exc)


def render_report_payload(payload):
    """
    Render a script result shaped as {"summary", "warnings", "rows", "failures"} (e.g. monthly_volume).
    Returns False for any other payload so the generic rendering applies.
    """
    if not (isinstance(payload, dict) and isinstance(payload.get("rows"), list) and "summary" in payload):
        return False

    for warning in payload.get("warnings") or []:
        st.warning(warning)

    summary = payload.get("summary") or {}
    caption_parts = [
        f"{label}: {summary[key]}"
        for key, label in (
            ("months", "Months"),
            ("connectors", "Exchanges"),
            ("pairs_requested", "Pairs requested"),
            ("pairs_with_volume", "Pairs with volume"),
            ("failed_results", "Failed results"),
            ("duration_seconds", "Duration (s)"),
        )
        if summary.get(key) not in (None, "")
    ]
    if caption_parts:
        st.caption(" | ".join(str(part) for part in caption_parts))
    if summary.get("csv_path"):
        st.caption(f"Full results (including failures) saved on the server: {summary['csv_path']}")

    rows = payload.get("rows") or []
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    else:
        st.info("No volume data was returned.")

    failures = payload.get("failures") or []
    if failures:
        with st.expander(f"Failures ({summary.get('failed_results', len(failures))})", expanded=False):
            for failure in failures:
                if not isinstance(failure, dict):
                    st.code(str(failure), language=None, wrap_lines=True)
                    continue
                label = " · ".join(str(failure[key]) for key in ("connector", "trading_pair", "month")
                                   if failure.get(key) not in (None, ""))
                details = {key: value for key, value in failure.items()
                           if key not in ("connector", "trading_pair", "month", "error")}
                st.markdown(f"**{label or 'Failure'}**")
                st.code(str(failure.get("error") or details or "No error message"), language=None, wrap_lines=True)
                if details and failure.get("error"):
                    st.caption(", ".join(f"{key}: {value}" for key, value in details.items()))
    return True


def render_output(result):
    status = result.get("status", "unknown")
    if status == "success":
        st.success("Script completed successfully")
    else:
        st.error("Script failed")

    rows = result.get("data")
    if isinstance(rows, list) and rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    result_payload = result.get("result")
    if result_payload is not None:
        if isinstance(result_payload, str):
            try:
                result_payload = json.loads(result_payload)
            except json.JSONDecodeError:
                st.warning("Result payload is not valid JSON.")
                st.text(result_payload)
                result_payload = None

        if render_report_payload(result_payload):
            pass
        elif isinstance(result_payload, list):
            st.dataframe(pd.DataFrame(result_payload), use_container_width=True, hide_index=True)
        elif isinstance(result_payload, dict):
            st.dataframe(pd.DataFrame([result_payload]), use_container_width=True, hide_index=True)
        elif result_payload is not None:
            st.json(result_payload)

    output = result.get("output")
    if output is not None:
        try:
            parsed_output = json.loads(output)
            if render_report_payload(parsed_output):
                pass
            elif isinstance(parsed_output, list):
                st.dataframe(pd.DataFrame(parsed_output), use_container_width=True, hide_index=True)
            elif isinstance(parsed_output, dict):
                st.dataframe(pd.DataFrame([parsed_output]), use_container_width=True, hide_index=True)
            else:
                st.text(output)
        except json.JSONDecodeError:
            st.code(output or "", language="text")

        st.caption(
            f"Run ID: {result.get('run_id')} | "
            f"Started: {result.get('started_at')} | "
            f"Completed: {result.get('completed_at')} | "
            f"Return code: {result.get('return_code')}"
        )
        render_email_status(result.get("email_status"))


JOB_ACTIVE_STATUSES = ("queued", "running")
JOB_POLL_SECONDS = 2
EMAIL_ACTIVE_STATUSES = ("pending", "sending")
EMAIL_MAX_POLLS = 30


def _job_duration(job):
    start = pd.to_datetime(job.get("started_at"), errors="coerce", utc=True)
    end = pd.to_datetime(job.get("completed_at"), errors="coerce", utc=True)
    if pd.isna(start):
        return None
    if pd.isna(end):
        end = pd.Timestamp.now(tz="UTC")
    return int((end - start).total_seconds())


def _job_status_line(job):
    status = job.get("status")
    script = format_script_label(job.get("script_name", ""))
    if status == "queued":
        return f"⏳ {script}: queued, waiting for another large run to finish"
    if status == "running":
        elapsed = _job_duration(job)
        limit = job.get("timeout_seconds")
        return f"🔄 {script}: running for {elapsed or 0}s (limit {limit}s)"
    return f"{script}: {status}"


def render_job(job):
    """Render a finished background job: outcome banner, error or result."""
    status = job.get("status")
    duration = _job_duration(job)
    took = f" in {duration}s" if duration is not None else ""
    if status == "success":
        st.success(f"Script completed{took}")
        payload = job.get("result")
        if not render_report_payload(payload):
            if isinstance(payload, list) and payload:
                st.dataframe(pd.DataFrame(payload), use_container_width=True, hide_index=True)
            elif isinstance(payload, dict):
                st.dataframe(pd.DataFrame([payload]), use_container_width=True, hide_index=True)
            elif payload is not None:
                st.json(payload)
    elif status == "cancelled":
        st.warning(job.get("error") or "Cancelled")
    elif status == "timeout":
        st.error(job.get("error") or "The run timed out")
    else:
        st.error(f"Script failed: {job.get('error') or 'unknown error'}")
    render_email_status(job.get("email_status"))
    st.caption(f"Job ID: {job.get('job_id')} | Created: {job.get('created_at')} | Completed: {job.get('completed_at')}")


def render_email_status(email_status):
    if not email_status:
        return
    if email_status.startswith("sent"):
        st.caption(f"📧 Email {email_status}")
    elif email_status in ("pending", "sending"):
        st.caption(f"📧 Email {email_status}…")
    else:
        st.warning(f"📧 Email {email_status}")


@st.fragment(run_every=JOB_POLL_SECONDS)
def render_running_job(job_id):
    """
    Status of a queued/running job. A fragment refreshes on its own, so the page itself finishes loading;
    polling in a loop instead would leave old copies of elements on screen until the job ends.
    """
    try:
        job = backend_api_client.scripts.get_script_job(job_id)
    except Exception as exc:
        st.warning(f"Lost contact with the API ({format_api_error(exc)}). Retrying...")
        return
    if job.get("status") not in JOB_ACTIVE_STATUSES:
        st.rerun()  # the whole page, to show the result

    status_col, cancel_col = st.columns([5, 1])
    status_col.info(_job_status_line(job))
    if cancel_col.button("Cancel run", key=f"cancel_job_{job_id}", use_container_width=True):
        try:
            backend_api_client.scripts.cancel_script_job(job_id)
        except Exception as exc:
            st.error(f"Could not cancel: {format_api_error(exc)}")
            return
        st.rerun()
    st.caption("If you reload or close this page, the run continues on the server. While it is running, "
               "select this script and click Run now with the same settings to show it again.")


@st.fragment(run_every=JOB_POLL_SECONDS)
def follow_result_email(job_id):
    """Refresh the page once a finished job's result email is sent or fails (checked for about a minute)."""
    polls = st.session_state.setdefault("_scripts_email_polls", {})
    polls[job_id] = polls.get(job_id, 0) + 1
    try:
        email_status = backend_api_client.scripts.get_script_job(job_id).get("email_status")
    except Exception:
        email_status = "pending"
    if email_status not in EMAIL_ACTIVE_STATUSES or polls[job_id] >= EMAIL_MAX_POLLS:
        st.rerun()


def render_active_job(script_name, job_id):
    """Show a script's job: live status while it's queued/running, then its result."""
    try:
        job = backend_api_client.scripts.get_script_job(job_id)
    except Exception as exc:
        st.error(f"Could not load job {job_id}: {format_api_error(exc)}")
        if st.button("Dismiss", key=f"dismiss_job_{job_id}"):
            st.session_state.scripts_active_jobs.pop(script_name, None)
            st.rerun()
        return

    if job.get("status") in JOB_ACTIVE_STATUSES:
        render_running_job(job_id)
        return

    render_job(job)
    polls = st.session_state.get("_scripts_email_polls", {}).get(job_id, 0)
    if job.get("email_status") in EMAIL_ACTIVE_STATUSES and polls < EMAIL_MAX_POLLS:
        follow_result_email(job_id)


def build_run_payload(prefix, scripts):
    strategy_name = st.selectbox("Strategy", scripts, key=f"{prefix}_strategy")
    config_name = st.text_input(
        "Config name",
        key=f"{prefix}_config",
        placeholder="Optional, for scripts that require a config",
    )
    account_name = st.text_input("Account", key=f"{prefix}_account", placeholder="Optional")
    verbose = st.checkbox("Verbose output", key=f"{prefix}_verbose")
    extra_args_text = st.text_input("Extra args", key=f"{prefix}_extra_args", placeholder="Optional arguments appended to the command")
    return {
        "strategy_name": strategy_name,
        "config_name": config_name.strip() or None,
        "account_name": account_name or None,
        "verbose": verbose,
        "extra_args": f" {extra_args_text}" if extra_args_text else "",
    }


def schedules_to_overview_df(schedules):
    rows = []
    for item in schedules:
        cadence = (
            f"Every {item.get('interval_value')} {item.get('interval_unit')}"
            if item.get("interval_value") is not None and item.get("interval_unit")
            else "—"
        )
        enabled = item.get("enabled", True)
        status = "Active" if enabled else "Paused"
        rows.append(
            {
                "Name": item.get("name"),
                "Strategy": item.get("strategy_name"),
                "Cadence": cadence,
                "Next run": item.get("next_run_at"),
                "Last run": item.get("last_run_at") or "—",
                "Status": status,
            }
        )
    df = pd.DataFrame(rows)
    local_tz = datetime.now().astimezone().tzinfo
    for col in ("Next run", "Last run"):
        if col in df.columns and not df.empty:
            df[col] = pd.to_datetime(df[col], errors="coerce", utc=True).dt.tz_convert(local_tz)
            df[col] = df[col].dt.strftime("%Y-%m-%d %H:%M:%S").where(df[col].notna(), "—")
    return df


scripts = get_scripts()

scheduled_tab, instant_tab = st.tabs(["Scheduled Workflows", "Instant Run"])

with scheduled_tab:
    st.caption("Recurring strategy runs managed by the API. Create workflows, run on demand, and review past output.")

    try:
        schedules = backend_api_client.scripts.list_script_schedules()
    except Exception as exc:
        st.error(f"Failed to fetch schedules: {exc}")
        schedules = []

    if schedules:
        st.subheader("All scheduled workflows")
        st.dataframe(schedules_to_overview_df(schedules), use_container_width=True, hide_index=True)

        schedule_labels = {item["name"]: item["id"] for item in schedules}
        selected_label = st.selectbox("Workflow", list(schedule_labels.keys()))
        selected_schedule_id = schedule_labels[selected_label]
        selected_schedule = next(s for s in schedules if s["id"] == selected_schedule_id)
        selected_name = selected_schedule["name"]
        is_enabled = selected_schedule.get("enabled", True)

        run_col, toggle_col, edit_col, delete_col = st.columns(4)
        with run_col:
            if st.button("Run now", type="primary", use_container_width=True):
                try:
                    started = backend_api_client.scripts.start_script_schedule_now(selected_schedule_id)
                    st.success(started.get("message") or "Started; the result will appear in the run history.")
                except Exception as exc:
                    st.error(f"Could not start the scheduled run: {format_api_error(exc)}")
        with toggle_col:
            toggle_label = "Deactivate" if is_enabled else "Activate"
            if st.button(toggle_label, use_container_width=True):
                try:
                    backend_api_client.scripts.set_script_schedule_enabled(selected_schedule_id, not is_enabled)
                    st.success(f"Schedule {'paused' if is_enabled else 'resumed'}")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Failed to update schedule: {exc}")
        with edit_col:
            if st.button("Edit", use_container_width=True):
                st.session_state.scripts_edit_target = (
                    None if st.session_state.scripts_edit_target == selected_schedule_id else selected_schedule_id
                )
                st.rerun()
        with delete_col:
            if st.button("Delete", use_container_width=True):
                try:
                    backend_api_client.scripts.delete_script_schedule(selected_schedule_id)
                    st.session_state.scripts_edit_target = None
                    st.success("Schedule deleted")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Failed to delete schedule: {exc}")

        if not is_enabled:
            st.info(f"'{selected_name}' is paused and will not run automatically until reactivated.")

        if st.session_state.scripts_edit_target == selected_schedule_id:
            with st.expander(f"Edit config: {selected_name}", expanded=True):
                strategy_name = selected_schedule["strategy_name"]
                config_name = selected_schedule.get("config_name")
                if not config_name:
                    st.info("This schedule has no editable config file.")
                else:
                    try:
                        with audit_logged():
                            current_config = backend_api_client.scripts.get_script_config(config_name)
                    except Exception as exc:
                        st.error(f"Failed to load config: {exc}")
                        current_config = {}

                    _, config_template = build_script_run_body(strategy_name)
                    if config_template:
                        email_fields = email_field_names(config_template)
                        saved_emails = ", ".join(selected_schedule.get("notify_emails") or [])
                        updated_config = render_config_inputs(
                            config_template, prefix=f"edit_{selected_schedule_id}",
                            overrides={**(current_config or {}), **{name: saved_emails for name in email_fields}},
                        )
                        edit_recipients, edit_email_error = pop_email_recipients(config_template, updated_config)
                        if edit_email_error:
                            st.error(edit_email_error)
                        if st.button("Save changes", type="primary", key=f"save_edit_{selected_schedule_id}",
                                     disabled=bool(edit_email_error)):
                            try:
                                backend_api_client.scripts.create_or_update_script_config(
                                    config_name,
                                    build_saved_script_config(strategy_name, updated_config),
                                )
                                if email_fields:
                                    backend_api_client.scripts.set_script_schedule_notifications(
                                        selected_schedule_id, edit_recipients
                                    )
                                st.success("Config updated")
                                st.session_state.scripts_edit_target = None
                                st.rerun()
                            except Exception as exc:
                                st.error(f"Failed to update config: {format_api_error(exc)}")
                    else:
                        st.info("No config template was returned for this script.")

        with st.expander(
            f"Run history: {selected_name} (up to 50 outputs)",
            expanded=st.session_state.scripts_history_expanded,
        ):
            try:
                with audit_logged():
                    history = backend_api_client.scripts.get_script_schedule_history(selected_schedule_id, limit=50)
                runs = history.get("runs", [])
            except Exception as exc:
                st.error(f"Failed to fetch history: {exc}")
                runs = []

            if runs:
                for run in runs:
                    with st.expander(
                        f"{run.get('completed_at')} | {run.get('status')} | {run.get('run_id')}",
                        expanded=False,
                    ):
                        render_output(run)
            else:
                st.info("No stored outputs for this workflow yet.")
    else:
        st.info("No scheduled workflows yet. Create one below.")

    st.divider()
    with st.expander("Create scheduled workflow"):
        if not scripts:
            st.info("No scripts are currently available from the API.")
        else:
            name = st.text_input("Schedule name", placeholder="e.g. update hourly balance")
            default_index = scripts.index("spread_capture_standalone") if "spread_capture_standalone" in scripts else 0
            selected_script = st.selectbox(
                "Script",
                scripts,
                index=default_index,
                format_func=format_script_label,
                key="schedule_script_name"
            )
            default_body, config_template = build_script_run_body(selected_script)

            if config_template:
                with st.expander("Config template", expanded=False):
                    st.json(config_template)
            else:
                st.info("No config template was returned for this script. You can still edit and submit the JSON body.")

            default_body, config_template = build_script_run_body(selected_script)

            if config_template:
                st.subheader("Config inputs")
                config = render_config_inputs(config_template, prefix=f"schedule_{selected_script}")
            else:
                st.info("No config template was returned for this script.")
                config = {}
            verbose = st.checkbox("Verbose output", key="schedule_verbose")
            interval_value = st.number_input("Every", min_value=1, value=60, step=1)
            interval_unit = st.selectbox("Unit", ["minutes", "hours", "weeks"])
            schedule_recipients, schedule_email_error = pop_email_recipients(config_template, config)
            if schedule_email_error:
                st.error(schedule_email_error)
            if st.button("Create schedule", type="primary", disabled=bool(schedule_email_error)):
                try:
                    schedule_name = (name or f"{selected_script} schedule").strip()
                    if any(s.get("name", "").strip().lower() == schedule_name.lower() for s in schedules):
                        raise ValueError(f"A schedule named '{schedule_name}' already exists. Choose a different name.")

                    run_body = {"script_name": selected_script,"config": config,}

                    if not isinstance(run_body, dict):
                        raise ValueError("Request JSON must be an object.")

                    run_body["script_name"] = selected_script
                    config = run_body.get("config") or {}
                    if not isinstance(config, dict):
                        raise ValueError("Request JSON config must be an object.")

                    config_name = make_script_config_name(name, selected_script)
                    backend_api_client.scripts.create_or_update_script_config(
                        config_name,
                        build_saved_script_config(selected_script, config),
                    )

                    schedule = backend_api_client.scripts.create_script_schedule(
                        {
                            "strategy_name": selected_script,
                            "script_name": selected_script,
                            "config_name": config_name,
                            "config": config,
                            "run_request": run_body,
                            "verbose": verbose,
                            "name": schedule_name,
                            "interval_value": int(interval_value),
                            "interval_unit": interval_unit,
                            "notify_emails": schedule_recipients,
                        }
                    )
                    st.success(f"Created schedule: {schedule.get('name')} using config {config_name}")
                    st.rerun()
                except json.JSONDecodeError as exc:
                    st.error(f"Invalid JSON: {exc}")
                except Exception as exc:
                    st.error(f"Failed to create schedule: {exc}")

with instant_tab:
    st.caption("One-off run on the API server. It keeps running if you reload or close this page, "
               "but its result won't be shown here.")
    st.subheader("Run once")

    if not scripts:
        st.info("No scripts are currently available from the API.")
    else:
        instant_default_index = scripts.index("spread_capture_standalone") if "spread_capture_standalone" in scripts else 0
        selected_script = st.selectbox(
            "Script",
            scripts,
            index=instant_default_index,
            format_func=format_script_label,
            key="instant_script_name"
        )

        default_body, config_template = build_script_run_body(selected_script)

        if config_template:
            with st.expander("Config template"):
                st.json(config_template)
        else:
            st.info("No config template was returned for this script. You can still edit and submit the JSON body.")

        if config_template:
            st.subheader("Config inputs")
            config = render_config_inputs(config_template, prefix=f"instant_{selected_script}")
        else:
            st.info("No config template was returned for this script.")
            config = {}
        instant_recipients, instant_email_error = pop_email_recipients(config_template, config)
        if instant_email_error:
            st.error(instant_email_error)
        if st.button("Run now", type="primary", disabled=bool(instant_email_error)):
            try:
                payload = {"script_name": selected_script, "config": config, "notify_emails": instant_recipients}
                job = backend_api_client.scripts.submit_script_job(payload)
                st.session_state.scripts_active_jobs[selected_script] = job["job_id"]
                if job.get("deduplicated"):
                    st.info("An identical run is already in progress; showing it instead of starting another.")
            except Exception as exc:
                st.error(f"Script run failed: {format_api_error(exc)}")

        active_job_id = st.session_state.scripts_active_jobs.get(selected_script)
        if active_job_id:
            st.divider()
            render_active_job(selected_script, active_job_id)
