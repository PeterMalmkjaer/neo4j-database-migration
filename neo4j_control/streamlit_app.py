"""Streamlit UI for Neo4j Control (Phase 0–1).

Prefer launching via project-root ``app.py`` after ``pip install -e .``.
When this file is targeted directly, ensure the repo root is on ``sys.path``
so ``import neo4j_control`` works (Streamlit otherwise puts *this* directory first).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import streamlit as st

try:
    from neo4j_control.audit import audit, read_audit_tail
    from neo4j_control.config import (
        NEO4J_IMAGE_PRESETS,
        ensure_runtime_dirs,
        get_settings,
    )
    from neo4j_control.logging_setup import setup_logging
    from neo4j_control.services.aura import AuraClient
    from neo4j_control.services.desktop import (
        DesktopLifecycleError,
        desktop_start,
        desktop_stop,
        discover_desktop_dbms,
    )
    from neo4j_control.services.docker_discover import discover_docker_neo4j
    from neo4j_control.services.docker_neo4j import (
        DockerUnavailableError,
        LifecycleError,
        Neo4jDockerService,
        docker_available,
    )
    from neo4j_control.services.dump_loader import (
        TINY_DUMP_BYTES,
        DumpLoadError,
        import_dump_to_stack,
        scan_dumps,
    )
    from neo4j_control.services.env_file import (
        ensure_env_file,
        get_env_value,
        mask_secret,
        upsert_env_values,
    )
    from neo4j_control.services.backup import (
        BackupError,
        create_offline_backup,
        list_backups,
        restore_stack_from_backup,
    )
    from neo4j_control.services.mcp import McpActivator
    from neo4j_control.ic_papers.constants import IC_PAPERS_STACK
    from neo4j_control.ic_papers.service import (
        IngestError,
        embed_pending,
        ingest_mmd_text,
        ingest_pdf_path,
        search_chunks,
    )
    from neo4j_control.ic_papers.settings import load_ic_settings
    from neo4j_control.services.registry import RegistryError
    from neo4j_control.services.stack_policy import (
        DEFAULT_RETENTION_MIN,
        StackControl,
        load_stack_control,
        save_stack_control,
    )
except ModuleNotFoundError as exc:
    if getattr(exc, "name", "") == "neo4j_control" or "neo4j_control" in str(exc):
        raise ModuleNotFoundError(
            "Package 'neo4j_control' is not importable.\n\n"
            "Your traceback shows system Frameworks Streamlit and/or an outdated tree.\n"
            "From the repo root, use the project venv (not /Library/Frameworks/...):\n\n"
            "  git pull\n"
            "  python3 -m venv .venv && source .venv/bin/activate\n"
            "  python -m pip install -e .\n"
            "  python -m streamlit run app.py --server.port 8517 --server.address 127.0.0.1\n\n"
            "Or: ./run_app.sh\n"
            "In PyCharm, set the interpreter to .venv and run module 'streamlit' with\n"
            "parameters: run app.py --server.port 8517 --server.address 127.0.0.1\n"
        ) from exc
    raise

settings = ensure_runtime_dirs(get_settings())
logger = setup_logging(settings)
svc = Neo4jDockerService(settings)
mcp = McpActivator(settings)


def get_aura_client() -> AuraClient:
    """Build Aura client from current .env / process env (after Settings save)."""
    return AuraClient(
        client_id=get_env_value("AURA_CLIENT_ID"),
        client_secret=get_env_value("AURA_CLIENT_SECRET"),
    )

st.set_page_config(
    page_title="Neo4j Control",
    page_icon="⬡",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
      .block-container { padding-top: 1.25rem; max-width: 1100px; }
      div[data-testid="stMetricValue"] { font-size: 1.35rem; }
    </style>
    """,
    unsafe_allow_html=True,
)


def _docker_banner() -> None:
    ok, detail = docker_available()
    if ok:
        st.success(f"Docker Compose available — {detail}")
    else:
        st.warning(
            f"**Docker not available:** {detail}. "
            "You can still create/list/delete **definitions** (compose files + registry). "
            "Start/stop need Docker on this machine."
        )


def _refresh() -> None:
    st.session_state.pop("instances_cache", None)


_CUSTOM_IMAGE_OPTION = "__custom__"


def _select_neo4j_image(key_prefix: str, default_image: str | None = None) -> str:
    """Render a Neo4j Docker image tag selector (verified presets + custom tag)."""
    preset_tags = [tag for tag, _ in NEO4J_IMAGE_PRESETS]
    preset_labels = {tag: f"{tag} — {desc}" for tag, desc in NEO4J_IMAGE_PRESETS}
    options = [*preset_tags, _CUSTOM_IMAGE_OPTION]

    default_val = default_image or settings.neo4j_image
    if default_val in preset_tags:
        default_idx = preset_tags.index(default_val)
        custom_default = ""
    else:
        default_idx = len(preset_tags)
        custom_default = default_val

    choice = st.selectbox(
        "Neo4j Docker image",
        options=options,
        index=default_idx,
        format_func=lambda opt: (
            "Custom image tag…" if opt == _CUSTOM_IMAGE_OPTION else preset_labels[opt]
        ),
        key=f"{key_prefix}-image-preset",
        help="Match the Neo4j version of your Desktop DBMS or .dump archive.",
    )
    if choice == _CUSTOM_IMAGE_OPTION:
        return st.text_input(
            "Custom Neo4j image tag",
            value=custom_default or settings.neo4j_image,
            placeholder="neo4j:2025.11.2-community",
            key=f"{key_prefix}-image-custom",
        ).strip()
    return choice


def page_overview() -> None:
    st.title("Database overview")
    st.caption(
        "Sky (Aura) · Neo4j Desktop (lokalt) · Docker (Control + andre containere). "
        "Genindlæs for at opdatere status."
    )
    if st.button("Refresh all sources", type="primary"):
        audit("overview.refresh", result="ok")
        st.rerun()

    # ——— Aura (cloud) ———
    st.subheader("Aura (sky)")
    probe = get_aura_client().probe()
    if probe.ok:
        st.success(probe.message)
    elif probe.configured:
        st.error(probe.message)
    else:
        st.info(
            "Aura er ikke konfigureret. Det er **API credentials** fra "
            "[console.neo4j.io](https://console.neo4j.io) (Account → API credentials) — "
            "ikke database-password. Indtast dem under **Settings**, eller fjern dem dér."
        )
    if probe.instances:
        rows = [
            {
                "name": i.get("name"),
                "status": i.get("status"),
                "connection": i.get("connection_url"),
                "region": i.get("region"),
                "id": i.get("id"),
            }
            for i in probe.instances
        ]
        st.dataframe(rows, use_container_width=True, hide_index=True)
    elif probe.configured and probe.ok:
        st.write("Ingen Aura-instanser på denne konto.")

    st.divider()

    # ——— Neo4j Desktop ———
    st.subheader("Neo4j Desktop (lokalt)")
    st.caption(
        "Status bruger nu pid + port (ikke bare “port 7687 åben”). "
        "Flere DBMS deler ofte 7687 — kun én kan køre. "
        "**Fuld styring** af Docker er under Docker lifecycle; Desktop start/stop "
        "virker kun hvis et `neo4j`-script findes (ellers brug Neo4j Desktop-appen)."
    )
    desktop, desk_notes = discover_desktop_dbms()
    for note in desk_notes:
        st.info(note)
    if not desktop and not desk_notes:
        st.info("Ingen Desktop DBMS fundet.")
    for dbms in desktop:
        with st.container(border=True):
            c1, c2, c3 = st.columns([2, 2, 2])
            with c1:
                st.markdown(f"**{dbms.name}**")
                st.caption(f"ID `{dbms.id}` · {dbms.version or 'version?'}")
                if dbms.status_detail:
                    st.caption(dbms.status_detail)
            with c2:
                st.write(f"Status: `{dbms.status}`")
                st.write(dbms.bolt_uri or "Bolt port ukendt")
                dbs = ", ".join(d.name for d in dbms.databases) or "(ingen databases endnu)"
                st.write(f"Databases: {dbs}")
            with c3:
                st.caption(dbms.path)
                if dbms.controllable:
                    b1, b2 = st.columns(2)
                    with b1:
                        if st.button(
                            "Start",
                            key=f"desk-start-{dbms.id}",
                            disabled=dbms.status == "running",
                        ):
                            try:
                                msg = desktop_start(dbms.id)
                                audit("desktop.start", instance=dbms.name, result="ok")
                                st.success(msg)
                                st.rerun()
                            except DesktopLifecycleError as exc:
                                audit(
                                    "desktop.start",
                                    instance=dbms.name,
                                    result="error",
                                    detail={"error": str(exc)[:500]},
                                )
                                st.error(str(exc))
                    with b2:
                        if st.button(
                            "Stop",
                            key=f"desk-stop-{dbms.id}",
                            disabled=dbms.status == "stopped",
                        ):
                            try:
                                msg = desktop_stop(dbms.id)
                                audit("desktop.stop", instance=dbms.name, result="ok")
                                st.success(msg)
                                st.rerun()
                            except DesktopLifecycleError as exc:
                                st.error(str(exc))
                else:
                    st.caption("Start/stop: brug Neo4j Desktop (ingen neo4j-bin fundet).")

    st.divider()

    # ——— Docker ———
    st.subheader("Docker")
    docker_views, docker_notes = discover_docker_neo4j(svc)
    for note in docker_notes:
        st.warning(note)
    running = [v for v in docker_views if v.status == "running"]
    startable = [v for v in docker_views if v.can_start and v.managed]
    m1, m2, m3 = st.columns(3)
    m1.metric("Docker Neo4j (alle)", len(docker_views))
    m2.metric("Kørende nu", len(running))
    m3.metric("Kan startes (Control)", len(startable))

    if not docker_views:
        st.info("Ingen Docker Neo4j endnu. Opret under **Docker lifecycle**.")
    for v in docker_views:
        with st.container(border=True):
            c1, c2, c3 = st.columns([2, 2, 2])
            with c1:
                badge = "Control" if v.managed else "andet Docker"
                st.markdown(f"**{v.name}** · _{badge}_")
                st.caption(v.detail)
            with c2:
                st.write(f"Status: `{v.status}`")
                st.write(v.bolt_uri or "—")
                if v.image:
                    st.caption(v.image)
            with c3:
                if v.managed and v.can_start:
                    if st.button("Start", key=f"ov-start-{v.name}"):
                        try:
                            with st.spinner(f"Starter {v.name}…"):
                                svc.start(v.name)
                            st.success(f"Startet {v.name}")
                            st.rerun()
                        except (DockerUnavailableError, LifecycleError, RegistryError) as exc:
                            st.error(str(exc))
                elif v.managed and v.status == "running":
                    if st.button("Stop", key=f"ov-stop-{v.name}"):
                        try:
                            svc.stop(v.name)
                            st.rerun()
                        except (DockerUnavailableError, LifecycleError, RegistryError) as exc:
                            st.error(str(exc))
                elif not v.managed:
                    st.caption("Ikke styret af Control — brug Docker Desktop/CLI.")


def page_instances() -> None:
    st.title("Docker lifecycle")
    st.caption("Create / start / stop / delete Compose stacks. See Overview for Desktop + Aura.")
    _docker_banner()

    col_a, col_b = st.columns([2, 1])
    with col_a:
        if st.button("Refresh list", type="secondary"):
            _refresh()
            try:
                instances = svc.list_instances()
            except Exception as exc:  # noqa: BLE001
                st.error(str(exc))
                instances = svc.registry.list()
        else:
            try:
                instances = svc.list_instances()
            except Exception:  # noqa: BLE001
                instances = svc.registry.list()
    with col_b:
        st.metric("Local instances", len(instances))

    if not instances:
        st.info("No local instances yet. Create one below.")
    else:
        for inst in instances:
            with st.container(border=True):
                c1, c2, c3 = st.columns([2, 2, 2])
                with c1:
                    st.subheader(inst.name)
                    st.write(f"Status: `{inst.status}`")
                    if inst.source_dump:
                        st.caption(f"Dump: `{inst.source_dump}`")
                    if inst.node_count is not None or inst.relationship_count is not None:
                        st.caption(
                            f"Verified: {inst.node_count or 0:,} nodes · "
                            f"{inst.relationship_count or 0:,} rels"
                        )
                    if inst.last_error:
                        st.caption(f"Last error: {inst.last_error}")
                with c2:
                    st.write(f"Bolt: `{inst.bolt_uri}`")
                    st.write(f"HTTP: `{inst.http_uri}`")
                    st.caption(f"Image: `{inst.image}`")
                ctrl = load_stack_control(inst)
                with st.expander("MCP write & backup retention", expanded=False):
                    write_on = st.checkbox(
                        "Allow write-cypher via neo4j-ondemand",
                        value=ctrl.mcp_write_enabled,
                        key=f"mcp-write-{inst.name}",
                        help="When enabled, first write in a gateway session triggers an offline backup.",
                    )
                    retention = st.number_input(
                        "Minimum backups to keep",
                        min_value=10,
                        value=max(10, ctrl.backup_retention_min),
                        step=1,
                        key=f"retention-{inst.name}",
                    )
                    if st.button("Save stack policy", key=f"save-policy-{inst.name}"):
                        new_ctrl = StackControl(
                            mcp_write_enabled=write_on,
                            database=ctrl.database,
                            backup_retention_min=int(retention),
                        )
                        save_stack_control(inst, new_ctrl)
                        audit(
                            "stack.policy",
                            instance=inst.name,
                            result="ok",
                            detail=new_ctrl.to_dict(),
                            settings=settings,
                        )
                        st.success("Saved stack.control.json")
                        st.rerun()

                with c3:
                    b1, b2, b3 = st.columns(3)
                    with b1:
                        if st.button("Start", key=f"start-{inst.name}", use_container_width=True):
                            try:
                                with st.spinner(f"Starting {inst.name}…"):
                                    svc.start(inst.name)
                                st.success(f"Started {inst.name}")
                                st.rerun()
                            except (DockerUnavailableError, LifecycleError, RegistryError) as exc:
                                st.error(str(exc))
                    with b2:
                        if st.button("Stop", key=f"stop-{inst.name}", use_container_width=True):
                            try:
                                with st.spinner(f"Stopping {inst.name}…"):
                                    svc.stop(inst.name)
                                st.success(f"Stopped {inst.name}")
                                st.rerun()
                            except (DockerUnavailableError, LifecycleError, RegistryError) as exc:
                                st.error(str(exc))
                    with b3:
                        if st.button(
                            "Verify",
                            key=f"verify-{inst.name}",
                            use_container_width=True,
                            disabled=inst.status != "running",
                            help="Check Bolt and count nodes/relationships",
                        ):
                            try:
                                with st.spinner(f"Verifying Bolt for {inst.name}…"):
                                    res = svc.verify_bolt(inst.name, timeout_s=30.0)
                                if res.ok:
                                    st.success(res.message)
                                    st.rerun()
                                else:
                                    st.error(res.message)
                            except (DockerUnavailableError, LifecycleError, RegistryError) as exc:
                                st.error(str(exc))

                with st.expander(f"Delete `{inst.name}` (typed confirm)", expanded=False):
                    st.error(
                        "This removes the Compose stack, volumes (by default), and registry entry. "
                        "Type the instance name to confirm."
                    )
                    confirm = st.text_input(
                        "Type instance name to delete",
                        key=f"del-confirm-{inst.name}",
                        placeholder=inst.name,
                    )
                    remove_vols = st.checkbox(
                        "Also remove Docker volumes (data)",
                        value=True,
                        key=f"del-vols-{inst.name}",
                    )
                    if st.button(
                        "Delete permanently",
                        key=f"del-btn-{inst.name}",
                        type="primary",
                        disabled=confirm.strip() != inst.name,
                    ):
                        try:
                            svc.delete(
                                inst.name,
                                confirm_name=confirm,
                                remove_volumes=remove_vols,
                            )
                            st.success(f"Deleted {inst.name}")
                            st.rerun()
                        except (LifecycleError, RegistryError, DockerUnavailableError) as exc:
                            st.error(str(exc))

    st.divider()
    st.subheader("Create local instance")
    create_image = _select_neo4j_image("create-stack", default_image=settings.neo4j_image)
    with st.form("create_form", clear_on_submit=True):
        name = st.text_input("Name", placeholder="demo-local", help="lowercase, hyphens ok")
        password = st.text_input(
            "Neo4j password",
            type="password",
            value=settings.default_password,
            help="Stored only in the stack's .env (gitignored).",
        )
        start_now = st.checkbox("Start after create", value=False)
        submitted = st.form_submit_button("Create", type="primary")
        if submitted:
            try:
                with st.spinner("Creating…"):
                    inst = svc.create(
                        name,
                        password=password or None,
                        image=create_image,
                        start=start_now,
                    )
                st.success(
                    f"Created **{inst.name}** · Image `{inst.image}` · "
                    f"Bolt `{inst.bolt_uri}` · status `{inst.status}`"
                )
                st.rerun()
            except (LifecycleError, RegistryError, DockerUnavailableError) as exc:
                st.error(str(exc))
            except Exception as exc:  # noqa: BLE001
                logger.exception("create failed")
                st.error(str(exc))


def page_import_dump() -> None:
    st.title("Import .dump into Docker")
    st.caption(
        f"Scan `{settings.dumps_dir}`, create an isolated Neo4j Community Docker stack "
        "(own folder, volumes, bridge network, and Bolt/HTTP ports), and load the `.dump` "
        "into its `neo4j` database."
    )
    _docker_banner()

    if st.button("Rescan dumps/", type="secondary"):
        st.rerun()

    dumps = scan_dumps(settings.dumps_dir)
    if not dumps:
        st.info(
            f"No `.dump` files found in `{settings.dumps_dir}`. "
            "Export a database with `neo4j-admin database dump` or from Aura Console "
            "and place the `.dump` file in `dumps/`."
        )
        return

    rows = [
        {
            "file": d.filename,
            "size": d.size_human,
            "inferred_db": d.inferred_db_name,
            "suggested_stack": d.suggested_stack_name,
            "status": "WARNING: tiny (<20 KB)" if d.is_tiny else ("OK" if d.magic_ok else "Check header"),
            "modified_utc": d.modified_at[:19].replace("T", " "),
        }
        for d in dumps
    ]
    st.dataframe(rows, use_container_width=True, hide_index=True)

    st.divider()
    by_name = {d.filename: d for d in dumps}
    selected_file = st.selectbox(
        "Select .dump archive",
        options=[d.filename for d in dumps],
        format_func=lambda fn: (
            f"{fn} ({by_name[fn].size_human}"
            f"{' — TINY <20 KB' if by_name[fn].is_tiny else ''})"
        ),
        key="import-dump-file",
    )
    dump_info = by_name[selected_file]

    if dump_info.warning:
        st.warning(dump_info.warning)

    allow_tiny = True
    if dump_info.is_tiny:
        allow_tiny = st.checkbox(
            f"I understand `{dump_info.filename}` is smaller than {TINY_DUMP_BYTES // 1024} KB "
            "and may represent an empty database; load it anyway.",
            value=False,
            key=f"import-allow-tiny-{dump_info.filename}",
        )

    c1, c2 = st.columns(2)
    with c1:
        stack_name = st.text_input(
            "Target stack name",
            value=dump_info.suggested_stack_name,
            key=f"import-stack-name-{dump_info.filename}",
            help="Lowercase letters, digits, hyphens (2–48 chars). One isolated stack per DB.",
        ).strip().lower()
    with c2:
        selected_image = _select_neo4j_image(
            "import-dump",
            default_image=NEO4J_IMAGE_PRESETS[0][0],
        )

    password = st.text_input(
        "Neo4j password (min 8 chars)",
        type="password",
        value=settings.default_password,
        key="import-dump-password",
        help="Stored only in the stack's gitignored .env file.",
    )

    o1, o2 = st.columns(2)
    with o1:
        verify_bolt = st.checkbox(
            "Start briefly & verify Bolt (node/relationship count)",
            value=True,
            key="import-verify-bolt",
        )
    with o2:
        stop_after = st.checkbox(
            "Stop container after verification (on-demand)",
            value=True,
            disabled=not verify_bolt,
            key="import-stop-after",
        )

    existing_reg = svc.registry.get(stack_name) if stack_name else None
    existing_dir = (settings.stacks_dir / stack_name).exists() if stack_name else False
    stack_exists = existing_reg is not None or existing_dir

    overwrite = False
    confirm_overwrite = ""
    if stack_exists:
        st.error(
            f"Stack `{stack_name}` already exists. Importing into the same name will "
            "**destroy its current Docker volumes and data** before loading the dump."
        )
        overwrite = st.checkbox(
            f"Overwrite existing stack `{stack_name}`",
            value=False,
            key=f"import-overwrite-{stack_name}",
        )
        confirm_overwrite = st.text_input(
            f"Type `{stack_name}` to confirm overwrite",
            value="",
            placeholder=stack_name,
            disabled=not overwrite,
            key=f"import-overwrite-confirm-{stack_name}",
        )

    docker_ok, _ = docker_available()
    can_submit = (
        bool(stack_name)
        and docker_ok
        and allow_tiny
        and (not stack_exists or (overwrite and confirm_overwrite.strip() == stack_name))
    )

    if st.button("Import .dump into Docker stack", type="primary", disabled=not can_submit):
        try:
            with st.spinner(f"Importing `{dump_info.filename}` into `{stack_name}`…"):
                res = import_dump_to_stack(
                    svc,
                    dump_info.path,
                    stack_name,
                    image=selected_image,
                    password=password or None,
                    overwrite=overwrite,
                    confirm_overwrite_name=confirm_overwrite,
                    allow_tiny=allow_tiny,
                    verify_bolt=verify_bolt,
                    stop_after_verify=stop_after,
                )
            st.success(
                f"Imported **{res.dump_filename}** into **{res.instance.name}** "
                f"(`{res.instance.image}`) · Bolt `{res.instance.bolt_uri}` · "
                f"HTTP `{res.instance.http_uri}` · status `{res.instance.status}`"
            )
            if res.verification:
                st.info(
                    f"{res.verification.message}"
                    + (
                        f" · Labels: {', '.join(res.verification.labels)}"
                        if res.verification.labels
                        else ""
                    )
                )
            with st.expander("Import steps", expanded=False):
                for step in res.steps:
                    st.write(f"- {step}")
        except (DumpLoadError, DockerUnavailableError, LifecycleError, RegistryError) as exc:
            st.error(str(exc))
        except Exception as exc:  # noqa: BLE001
            logger.exception("dump import failed")
            st.error(str(exc))


def page_ic_papers() -> None:
    st.title("ic-papers library")
    st.caption("Ingest Mathpix MMD/PDF into the ic-papers stack. Originals land in `library/ic-papers/`.")
    inst = svc.registry.get(IC_PAPERS_STACK)
    if not inst:
        st.warning("Stack `ic-papers` is not registered. Create it from Docker lifecycle first.")
        return
    ic = load_ic_settings()
    st.write(
        f"OpenAI: **{'configured' if ic.openai_configured else 'missing — chunks embed as pending'}** · "
        f"Mathpix: **{'configured' if ic.mathpix_configured else 'MMD upload only'}**"
    )

    tab_upload, tab_search, tab_embed = st.tabs(["Upload", "Search", "Embed pending"])
    with tab_upload:
        up_mmd = st.file_uploader("MMD / Markdown", type=["mmd", "md", "markdown"])
        up_pdf = st.file_uploader("PDF (Mathpix API)", type=["pdf"])
        confirm = st.checkbox("Confirm merge if duplicate DOI/title+year", value=False)
        if st.button("Ingest", type="primary"):
            try:
                svc.start(IC_PAPERS_STACK, wait_bolt=True)
                if up_pdf is not None:
                    tmp = settings.project_root / "library" / "ic-papers" / ".upload.pdf"
                    tmp.parent.mkdir(parents=True, exist_ok=True)
                    tmp.write_bytes(up_pdf.getvalue())
                    result = ingest_pdf_path(tmp, confirm_merge=confirm)
                elif up_mmd is not None:
                    text = up_mmd.getvalue().decode("utf-8")
                    result = ingest_mmd_text(text, confirm_merge=confirm, source_label="streamlit")
                else:
                    st.error("Upload MMD or PDF.")
                    st.stop()
                if result.get("needs_confirmation"):
                    st.warning(result.get("message"))
                    st.json(result.get("match"))
                else:
                    st.success(f"Ingested {result.get('paper_id')} ({result.get('embed_status')})")
            except (IngestError, DockerUnavailableError, LifecycleError) as exc:
                st.error(str(exc))

    with tab_search:
        q = st.text_input("Search chunks")
        if st.button("Search") and q.strip():
            try:
                with st.spinner("Starting stack if needed…"):
                    svc.start(IC_PAPERS_STACK, wait_bolt=True)
                hits = search_chunks(q.strip())
                st.json(hits)
            except Exception as exc:  # noqa: BLE001
                st.error(str(exc))

    with tab_embed:
        if st.button("Embed pending chunks (OpenAI)"):
            try:
                svc.start(IC_PAPERS_STACK, wait_bolt=True)
                st.json(embed_pending())
            except Exception as exc:  # noqa: BLE001
                st.error(str(exc))


def page_settings() -> None:
    st.title("Settings")
    st.markdown(
        """
**Aura API credentials** (ikke database-password / connection URI).

Disse nøgler kommer fra **Aura Console → Account → API credentials** — ikke fra
Bolt-URI, Neo4j-bruger/password eller Desktop.

- [Åbn Aura Console](https://console.neo4j.io) → log ind → **Account** / profil → **API credentials**
  (eller *API keys*) → opret Client ID + Client Secret.
- Appen gemmer dem kun i lokal `.env` (gitignored). Du behøver dem **ikke** for Docker/Desktop.

*These are Aura Console API keys (Client ID / Secret), not your DB URI password.*
        """
    )
    env_file = ensure_env_file()
    current_id = get_env_value("AURA_CLIENT_ID")
    current_secret = get_env_value("AURA_CLIENT_SECRET")
    configured = bool(current_id and current_secret)

    st.subheader("Aura credentials")
    st.write(
        f"Status: **{'konfigureret' if configured else 'ikke sat'}** · "
        f"fil: `{env_file}`"
    )
    if current_id:
        st.caption(f"Client ID nu: `{mask_secret(current_id, keep=6)}`")
    if current_secret:
        st.caption(f"Client Secret nu: `{mask_secret(current_secret, keep=4)}`")

    with st.form("aura_settings_form"):
        client_id = st.text_input(
            "AURA_CLIENT_ID (Client ID)",
            value=current_id,
            help="Fra Aura Console → API credentials — ikke database-password.",
            placeholder="fx Client ID fra console.neo4j.io",
        )
        client_secret = st.text_input(
            "AURA_CLIENT_SECRET (Client Secret)",
            value="",
            type="password",
            help="Tom = behold eksisterende secret. Skriv ny værdi for at erstatte.",
            placeholder="(uændret hvis tom)" if current_secret else "indsæt Client Secret",
        )
        submitted = st.form_submit_button("Gem i .env", type="primary")
        if submitted:
            try:
                updates: dict[str, str] = {}
                if client_id.strip():
                    updates["AURA_CLIENT_ID"] = client_id.strip()
                elif not current_id:
                    st.error("Client ID mangler.")
                    st.stop()
                if client_secret.strip():
                    updates["AURA_CLIENT_SECRET"] = client_secret.strip()
                elif not current_secret:
                    st.error("Client Secret mangler (første gang skal den udfyldes).")
                    st.stop()
                if not updates:
                    st.info("Ingen ændringer.")
                else:
                    upsert_env_values(updates)
                    audit(
                        "settings.aura.save",
                        result="ok",
                        detail={"keys": list(updates.keys())},
                    )
                    st.success("Gemt i .env — Overview kan nu liste Aura-instanser.")
                st.rerun()
            except OSError as exc:
                st.error(f"Kunne ikke skrive .env: {exc}")

    st.markdown("##### Fjern credentials")
    st.caption(
        "Sletter `AURA_CLIENT_ID` og `AURA_CLIENT_SECRET` fra lokal `.env`. "
        "Remove stored Aura API keys from `.env`."
    )
    if st.button(
        "Fjern Aura-credentials fra .env",
        type="secondary",
        disabled=not (current_id or current_secret),
        key="clear_aura_creds",
    ):
        try:
            upsert_env_values({"AURA_CLIENT_ID": "", "AURA_CLIENT_SECRET": ""})
            audit("settings.aura.clear", result="ok")
            st.success("Aura-credentials er fjernet fra .env.")
            st.rerun()
        except OSError as exc:
            st.error(f"Kunne ikke skrive .env: {exc}")

    st.divider()
    if st.button("Test Aura-forbindelse"):
        probe = get_aura_client().probe()
        audit(
            "settings.aura.probe",
            result="ok" if probe.ok else "error",
            detail={"configured": probe.configured, "count": len(probe.instances)},
        )
        if probe.ok:
            st.success(probe.message)
            if probe.instances:
                st.dataframe(
                    [
                        {
                            "name": i.get("name"),
                            "status": i.get("status"),
                            "connection": i.get("connection_url"),
                        }
                        for i in probe.instances
                    ],
                    use_container_width=True,
                    hide_index=True,
                )
        elif probe.configured:
            st.error(probe.message)
        else:
            st.warning(probe.message)

    st.divider()
    st.subheader("ic-papers (embeddings & Mathpix)")
    ic = load_ic_settings()
    st.caption(
        "OpenAI embeddings and Mathpix PDF conversion. Stored in project `.env` (gitignored)."
    )
    with st.form("ic_papers_settings"):
        openai = st.text_input(
            "OPENAI_API_KEY",
            value="",
            type="password",
            placeholder="(unchanged if empty)" if ic.openai_configured else "required for embeddings",
        )
        model = st.text_input("OPENAI_EMBEDDING_MODEL", value=ic.embedding_model)
        dim = st.number_input(
            "OPENAI_EMBEDDING_DIMENSIONS",
            min_value=256,
            max_value=3072,
            value=ic.embedding_dimensions,
        )
        mx_id = st.text_input("MATHPIX_APP_ID", value="", placeholder="unchanged if empty")
        mx_key = st.text_input("MATHPIX_APP_KEY", value="", type="password", placeholder="unchanged if empty")
        if st.form_submit_button("Save ic-papers keys", type="primary"):
            updates: dict[str, str] = {
                "OPENAI_EMBEDDING_MODEL": model.strip(),
                "OPENAI_EMBEDDING_DIMENSIONS": str(int(dim)),
            }
            if openai.strip():
                updates["OPENAI_API_KEY"] = openai.strip()
            if mx_id.strip():
                updates["MATHPIX_APP_ID"] = mx_id.strip()
            if mx_key.strip():
                updates["MATHPIX_APP_KEY"] = mx_key.strip()
            upsert_env_values(updates)
            audit("settings.ic_papers.save", result="ok", detail={"keys": list(updates.keys())})
            st.success("Saved to .env")
            st.rerun()


def page_aura() -> None:
    st.title("Aura sync")
    st.caption("List via Overview/Settings. Sync/move kommer senere.")
    probe = get_aura_client().probe()
    if not probe.configured:
        st.info("Ingen credentials — indtast dem under **Settings**.")
    elif probe.ok:
        st.success(probe.message)
    else:
        st.warning(probe.message)
    st.write("Planned actions:")
    st.markdown(
        """
        - Connect with Aura API credentials (Settings → `.env`)
        - List Aura instances (Overview)
        - Directional sync / move with dry-run + verify
        - Aura remains source of truth until sync verified
        """
    )
    if st.button("Probe Aura"):
        probe = get_aura_client().probe()
        audit(
            "aura.probe",
            result="ok" if probe.ok else "error",
            detail={"configured": probe.configured, "count": len(probe.instances)},
        )
        # Never dump secrets; strip raw blobs
        safe = [
            {k: v for k, v in i.items() if k != "raw"} for i in probe.instances
        ]
        st.json(
            {
                "configured": probe.configured,
                "ok": probe.ok,
                "message": probe.message,
                "instances": safe,
            }
        )


def page_backups() -> None:
    st.title("Backups")
    st.caption(
        f"Offline `.dump` files under `{settings.project_root / 'backups'}`. "
        "Restore requires typing the stack name. A pre-restore backup is taken automatically."
    )
    instances = svc.registry.list()
    if not instances:
        st.info("No stacks registered.")
        return
    stack_name = st.selectbox("Stack", options=[i.name for i in instances])
    inst = svc.registry.get(stack_name)
    if not inst:
        return
    ctrl = load_stack_control(inst)
    st.write(
        f"Retention: keep at least **{ctrl.backup_retention_min}** dumps "
        f"(minimum {DEFAULT_RETENTION_MIN})."
    )

    if st.button("Create backup now", type="primary"):
        try:
            with st.spinner(f"Stopping, dumping, restarting {stack_name}…"):
                rec = create_offline_backup(stack_name, reason="manual", trigger="streamlit")
            st.success(f"Wrote `{rec.filename}` ({rec.size_bytes:,} B)")
            st.code(f"sha256: {rec.sha256}")
            audit("backup.manual", instance=stack_name, result="ok", settings=settings)
            st.rerun()
        except (BackupError, DockerUnavailableError, LifecycleError, RegistryError) as exc:
            st.error(str(exc))

    records = list_backups(settings, stack_name)
    if not records:
        st.info("No backups yet for this stack.")
        return
    rows = [
        {
            "file": r.filename,
            "created": r.created_at,
            "size": f"{r.size_bytes:,}",
            "sha256": (r.sha256[:16] + "…") if r.sha256 else "—",
            "reason": r.reason,
        }
        for r in records
    ]
    st.dataframe(rows, use_container_width=True, hide_index=True)

    choice = st.selectbox("Restore from", options=[r.filename for r in records])
    selected = next(r for r in records if r.filename == choice)
    confirm = st.text_input("Type stack name to confirm restore", placeholder=stack_name)
    if st.button(
        "Restore selected backup",
        type="primary",
        disabled=confirm.strip() != stack_name,
    ):
        try:
            with st.spinner("Pre-restore backup, then load dump…"):
                restore_stack_from_backup(
                    stack_name,
                    Path(selected.path),
                    confirm_name=confirm,
                    settings=settings,
                )
            st.success(f"Restored from {choice}")
            st.rerun()
        except (BackupError, DumpLoadError, DockerUnavailableError, LifecycleError) as exc:
            st.error(str(exc))


def page_mcp() -> None:
    st.title("MCP on demand")
    st.caption(
        "Claude starts `neo4j-ondemand` per stack (stdio). The database boots on the first "
        "tool call, then stops after 15 minutes idle. Passwords stay in stack `.env` only."
    )
    views = mcp.all_views()
    if not views:
        st.info("No stacks under `data/stacks/`. Create one on **Docker lifecycle** first.")
        return

    rows = [
        {
            "stack": v.stack,
            "docker": v.docker_status,
            "bolt": v.bolt_uri,
            "gateway_pids": ", ".join(str(p) for p in v.gateway_pids) or "—",
            "last_start": v.last_start or "—",
            "last_stop": v.last_stop or "—",
        }
        for v in views
    ]
    st.dataframe(rows, use_container_width=True, hide_index=True)

    st.markdown("#### Claude Desktop snippet (no secrets)")
    st.code(mcp.claude_desktop_block(), language="json")
    st.caption(
        "Replace the old `neo4j-mcp` entries, restart Claude Desktop, and run tools only "
        "when you need a database."
    )


def page_logs() -> None:
    st.title("Logs & audit")
    tab1, tab2 = st.tabs(["Audit trail", "App log"])
    with tab1:
        events = read_audit_tail(80, settings)
        if not events:
            st.info(f"No audit events yet. File: `{settings.audit_log_path}`")
        else:
            st.dataframe(events, use_container_width=True, hide_index=True)
    with tab2:
        path = settings.app_log_path
        if path.exists():
            text = path.read_text(encoding="utf-8")
            st.code(text[-12000:] if len(text) > 12000 else text, language="log")
        else:
            st.info(f"No app log yet at `{path}`")


def main() -> None:
    with st.sidebar:
        st.markdown("### Neo4j Control")
        page = st.radio(
            "Navigate",
            [
                "Overview",
                "Docker lifecycle",
                "Import .dump",
                "Aura sync",
                "Settings",
                "ic-papers library",
                "MCP on demand",
                "Backups",
                "Logs & audit",
            ],
            label_visibility="collapsed",
        )
        st.divider()
        st.caption(f"Image pin: `{settings.neo4j_image}`")
        st.caption(f"Data: `{settings.data_dir}`")
        aura_ok = bool(get_env_value("AURA_CLIENT_ID") and get_env_value("AURA_CLIENT_SECRET"))
        st.caption(f"Aura: {'sat' if aura_ok else 'ikke sat'} (Settings)")

    if page == "Overview":
        page_overview()
    elif page == "Docker lifecycle":
        page_instances()
    elif page == "Import .dump":
        page_import_dump()
    elif page == "Aura sync":
        page_aura()
    elif page == "Settings":
        page_settings()
    elif page == "ic-papers library":
        page_ic_papers()
    elif page == "MCP on demand":
        page_mcp()
    elif page == "Backups":
        page_backups()
    else:
        page_logs()


if __name__ == "__main__":
    main()
