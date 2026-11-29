import os
import html
import uuid
import shutil
from fastapi import FastAPI, BackgroundTasks, UploadFile, File, Form, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from agent_core import run_daily_pipeline, load_applied_urls, save_applied_urls

UPLOAD_DIR = "uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)

app = FastAPI(title="Madhan's AI Job Hunter Agent")

DEFAULT_PREFS = {
    "roles_raw": "SDE 2 Java, Senior Full Stack Developer Java Angular",
    "expected_ctc": 26.0,
    "company_type": "Banking & Fintech GCCs (JPMorgan, Citi, Wells Fargo, etc.)",
    "locations_raw": "Hyderabad, Bengaluru",
    "max_jobs": 10,
    "resume_filename": "Madhan_Mohan_Konam_SDE2_Resume-v2.docx",
    "resume_path": "./Madhan_Mohan_Konam_SDE2_Resume-v2.docx",
}

SESSIONS: dict[str, dict] = {}


def get_or_create_session(sid: str | None) -> tuple[str, dict]:
    if sid and sid in SESSIONS:
        return sid, SESSIONS[sid]
    new_sid = sid or str(uuid.uuid4())[:8]
    SESSIONS[new_sid] = {
        "logs": ["Ready. Upload your resume (optional), set your session preferences, and tap 'Start Session & Fetch Jobs'."],
        "matched": [],
        "rejected": [],
        "is_running": False,
        "prefs": dict(DEFAULT_PREFS),
    }
    return new_sid, SESSIONS[new_sid]


def append_log(session_obj: dict, msg: str):
    print(f"[{msg}]")
    session_obj["logs"].append(msg)
    if len(session_obj["logs"]) > 150:
        session_obj["logs"].pop(0)


async def background_runner(sid: str):
    sess = SESSIONS[sid]
    sess["is_running"] = True
    try:
        result = await run_daily_pipeline(
            session_prefs=sess["prefs"],
            log_callback=lambda m: append_log(sess, m),
        )
        sess["matched"] = result.get("matched", [])
        sess["rejected"] = result.get("rejected", [])
    finally:
        sess["is_running"] = False
        append_log(sess, "=== Session Completed ===")


class ToggleAppliedRequest(BaseModel):
    url: str
    applied: bool


@app.post("/toggle-applied")
def toggle_applied(req: ToggleAppliedRequest, request: Request):
    sid = request.cookies.get("job_agent_sid")
    applied_urls = load_applied_urls()
    if req.applied:
        applied_urls.add(req.url)
    else:
        applied_urls.discard(req.url)
    save_applied_urls(applied_urls)

    if sid and sid in SESSIONS:
        for job in SESSIONS[sid]["matched"]:
            if job["url"] == req.url:
                job["applied"] = req.applied
    return {"ok": True, "applied": req.applied}


@app.post("/new-session")
def new_session(response: Response):
    fresh_sid = str(uuid.uuid4())[:8]
    get_or_create_session(fresh_sid)
    response.set_cookie(key="job_agent_sid", value=fresh_sid, httponly=False, samesite="lax")
    return {"ok": True, "sid": fresh_sid}


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, response: Response, sid: str | None = None):
    cookie_sid = sid or request.cookies.get("job_agent_sid")
    active_sid, sess = get_or_create_session(cookie_sid)
    response.set_cookie(key="job_agent_sid", value=active_sid, httponly=False, samesite="lax")

    is_running = sess["is_running"]
    prefs = sess["prefs"]
    matched_jobs = sess["matched"]
    rejected_jobs = sess["rejected"]
    logs = sess["logs"]

    status_text = "RUNNING" if is_running else "IDLE"
    btn_disabled = "disabled" if is_running else ""
    logs_html = "<br>".join(html.escape(line) for line in logs[::-1])
    active_resume_label = html.escape(prefs.get("resume_filename", "Default Resume"))
    current_max = int(prefs.get("max_jobs", 10))
    current_company = prefs.get("company_type", DEFAULT_PREFS["company_type"])

    company_options = [
        "Banking & Fintech GCCs (JPMorgan, Citi, Wells Fargo, etc.)",
        "Product & SaaS Companies (Microsoft, Intuit, Wise, Postman, etc.)",
        "High-Growth Funded Startups",
        "Enterprise IT & Consulting (EPAM, etc.)",
        "Any Reputed Tech Company",
    ]
    company_opts_html = "".join(
        f'<option value="{html.escape(opt, quote=True)}" {"selected" if opt == current_company else ""}>{html.escape(opt)}</option>'
        for opt in company_options
    )

    loading_html = ""
    if is_running:
        loading_html = f"""
        <div class="card loading-box">
            <div class="spinner"></div>
            <div>
                <div class="loading-title">Fetching the best jobs for you (up to {current_max})...</div>
                <div class="loading-sub">Scanning portals & evaluating fit against your uploaded resume and session filters.</div>
            </div>
        </div>
        """

    todo_html = ""
    if not is_running and matched_jobs:
        applied_urls = load_applied_urls()
        completed_count = sum(1 for j in matched_jobs if j["url"] in applied_urls)
        rows = []
        for idx, j in enumerate(matched_jobs):
            is_done = j["url"] in applied_urls
            checked_attr = "checked" if is_done else ""
            done_class = "todo-done" if is_done else ""
            safe_url = html.escape(j["url"], quote=True)
            safe_title = html.escape(j["title"])
            safe_company = html.escape(j["company"])
            safe_loc = html.escape(j.get("location", ""))
            safe_reason = html.escape(j.get("reason", ""))
            safe_pitch = html.escape(j.get("cover_note", ""))

            rows.append(f"""
            <div class="todo-item {done_class}" id="todo-row-{idx}">
                <input type="checkbox" class="todo-check" {checked_attr}
                       onchange="toggleJob('{safe_url}', this.checked, 'todo-row-{idx}')" />
                <div class="todo-content">
                    <div class="todo-top">
                        <a href="{safe_url}" target="_blank" rel="noopener noreferrer" class="job-link">
                            {safe_title} ↗
                        </a>
                        <span class="badge">{j['score']}%</span>
                    </div>
                    <div class="company">{safe_company} • {safe_loc}</div>
                    <div class="reason">{safe_reason}</div>
                    <div class="pitch"><strong>Pitch:</strong> {safe_pitch}</div>
                </div>
            </div>
            """)

        todo_html = f"""
        <div class="card">
            <div class="section-header">
                <h3>✅ Application To-Do Checklist ({completed_count}/{len(matched_jobs)} Applied)</h3>
                <span class="hint">Click a role to open its portal • Tick box once applied</span>
            </div>
            {''.join(rows)}
        </div>
        """
    elif not is_running and not matched_jobs and rejected_jobs:
        todo_html = """
        <div class="card">
            <h3>✅ Application To-Do Checklist (0 Matches)</h3>
            <p class="hint">No jobs met the match threshold in this run. Check the diagnostic list below to see why roles were skipped or failed.</p>
        </div>
        """

    failed_html = ""
    if not is_running and rejected_jobs:
        fail_rows = []
        for r in rejected_jobs:
            safe_url = html.escape(r["url"], quote=True)
            safe_title = html.escape(r["title"])
            safe_comp = html.escape(r["company"])
            safe_status = html.escape(r["status"])
            safe_detail = html.escape(r["detail"])
            tag_class = "tag-err" if "Error" in r["status"] else "tag-skip"

            fail_rows.append(f"""
            <div class="fail-item">
                <div class="todo-top">
                    <a href="{safe_url}" target="_blank" rel="noopener noreferrer" class="fail-link">
                        {safe_title} @ {safe_comp} ↗
                    </a>
                    <span class="tag {tag_class}">{safe_status}</span>
                </div>
                <div class="fail-detail">{safe_detail}</div>
            </div>
            """)

        failed_html = f"""
        <div class="card">
            <details open>
                <summary class="details-summary">⚠️ Unmatched / Failed Roles ({len(rejected_jobs)}) — Why they weren't shortlisted</summary>
                <div style="margin-top: 12px;">{''.join(fail_rows)}</div>
            </details>
        </div>
        """

    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>AI Job Hunter Agent</title>
        <style>
            body {{ font-family: system-ui, -apple-system, sans-serif; background: #0f172a; color: #f8fafc; padding: 16px; max-width: 760px; margin: auto; }}
            .card {{ background: #1e293b; border-radius: 12px; padding: 18px; margin-bottom: 16px; border: 1px solid #334155; }}
            .topbar {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }}
            .sid-pill {{ font-size: 12px; background: #0f172a; border: 1px solid #334155; padding: 4px 10px; border-radius: 999px; color: #94a3b8; }}
            .secondary-btn {{
                width: auto; margin-top: 0; padding: 8px 12px; font-size: 13px; font-weight: 600;
                background: #334155; color: #f8fafc; border: 1px solid #475569; border-radius: 8px; cursor: pointer;
            }}
            label {{ display: block; font-size: 13px; color: #94a3b8; margin-top: 12px; margin-bottom: 4px; font-weight: 600; }}
            input[type="text"], input[type="number"], select, input[type="file"] {{
                width: 100%; box-sizing: border-box; padding: 10px; border-radius: 8px;
                border: 1px solid #334155; background: #0f172a; color: #f8fafc; font-size: 14.5px;
            }}
            .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }}
            @media (max-width: 540px) {{ .grid-2 {{ grid-template-columns: 1fr; }} }}
            .file-meta {{ font-size: 12px; color: #38bdf8; margin-top: 4px; }}
            button.primary-btn {{
                width: 100%; margin-top: 16px; padding: 15px; font-size: 16px; font-weight: bold;
                background: #2563eb; color: white; border: none; border-radius: 10px; cursor: pointer;
            }}
            button:disabled {{ background: #475569; cursor: not-allowed; }}

            .loading-box {{ display: flex; align-items: center; gap: 16px; background: #172554; border-color: #3b82f6; }}
            .spinner {{
                width: 34px; height: 34px; border: 4px solid #3b82f6; border-top-color: #f8fafc;
                border-radius: 50%; animation: spin 0.9s linear infinite; flex-shrink: 0;
            }}
            @keyframes spin {{ to {{ transform: rotate(360deg); }} }}
            .loading-title {{ font-size: 17px; font-weight: 700; color: #93c5fd; }}
            .loading-sub {{ font-size: 13px; color: #cbd5e1; margin-top: 3px; }}

            .section-header {{ display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }}
            .section-header h3 {{ margin: 0; }}
            .hint {{ font-size: 12.5px; color: #94a3b8; }}
            .todo-item {{
                display: flex; align-items: flex-start; gap: 12px; background: #0f172a;
                border: 1px solid #334155; border-radius: 10px; padding: 14px; margin-top: 10px;
                transition: opacity 0.2s ease;
            }}
            .todo-item.todo-done {{ opacity: 0.58; border-color: #16a34a; }}
            .todo-item.todo-done .job-link {{ text-decoration: line-through; color: #94a3b8; }}
            .todo-check {{ width: 20px; height: 20px; margin-top: 3px; accent-color: #16a34a; cursor: pointer; flex-shrink: 0; }}
            .todo-content {{ flex: 1; min-width: 0; }}
            .todo-top {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; }}
            .job-link {{ color: #60a5fa; font-weight: 700; font-size: 16px; text-decoration: none; }}
            .job-link:hover {{ text-decoration: underline; }}
            .badge {{ background: #16a34a; color: white; padding: 3px 9px; border-radius: 999px; font-size: 12px; font-weight: bold; flex-shrink: 0; }}
            .company {{ color: #38bdf8; font-size: 13.5px; margin-top: 3px; font-weight: 600; }}
            .reason {{ font-size: 13px; color: #cbd5e1; margin: 6px 0; }}
            .pitch {{ font-size: 12.5px; background: #1e293b; padding: 8px 10px; border-radius: 6px; color: #e2e8f0; }}

            .details-summary {{ cursor: pointer; font-weight: 700; font-size: 15px; color: #fbbf24; }}
            .fail-item {{ background: #0f172a; border: 1px solid #334155; border-radius: 8px; padding: 10px 12px; margin-top: 8px; }}
            .fail-link {{ color: #cbd5e1; font-weight: 600; font-size: 14px; text-decoration: none; }}
            .fail-link:hover {{ text-decoration: underline; }}
            .fail-detail {{ font-size: 12.5px; color: #fca5a5; margin-top: 4px; }}
            .tag {{ padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; flex-shrink: 0; }}
            .tag-err {{ background: #7f1d1d; color: #fecaca; }}
            .tag-skip {{ background: #334155; color: #cbd5e1; }}

            .logs {{ background: #020617; padding: 12px; border-radius: 8px; font-family: monospace; font-size: 12px; max-height: 280px; overflow-y: auto; line-height: 1.5; color: #cbd5e1; }}
        </style>
        <script>
            async function startSession(e) {{
                e.preventDefault();
                const formData = new FormData();
                formData.append('roles_raw', document.getElementById('roles').value);
                formData.append('expected_ctc', document.getElementById('ctc').value);
                formData.append('company_type', document.getElementById('company_type').value);
                formData.append('locations_raw', document.getElementById('locations').value);
                formData.append('max_jobs', document.getElementById('max_jobs').value);

                const fileInput = document.getElementById('resume_file');
                if (fileInput.files.length > 0) {{
                    formData.append('resume_file', fileInput.files[0]);
                }}

                await fetch('/start', {{
                    method: 'POST',
                    body: formData
                }});
                location.reload();
            }}

            async function createFreshSession() {{
                await fetch('/new-session', {{ method: 'POST' }});
                location.reload();
            }}

            async function toggleJob(url, applied, rowId) {{
                const row = document.getElementById(rowId);
                if (applied) row.classList.add('todo-done');
                else row.classList.remove('todo-done');

                await fetch('/toggle-applied', {{
                    method: 'POST',
                    headers: {{ 'Content-Type': 'application/json' }},
                    body: JSON.stringify({{ url: url, applied: applied }})
                }});
            }}

            setTimeout(() => {{ if ("{status_text}" === "RUNNING") location.reload(); }}, 4000);
        </script>
    </head>
    <body>
        <div class="card">
            <div class="topbar">
                <h2 style="margin:0;">🚀 AI Job Hunter — Session Setup</h2>
                <div style="display:flex; align-items:center; gap:8px;">
                    <span class="sid-pill">Session: {html.escape(active_sid)}</span>
                    <button type="button" class="secondary-btn" onclick="createFreshSession()" {btn_disabled}>+ New Session</button>
                </div>
            </div>
            <form onsubmit="startSession(event)">
                <label for="resume_file">Upload Resume (.pdf, .docx, .md — optional if already saved)</label>
                <input id="resume_file" type="file" accept=".pdf,.docx,.md,.txt" />
                <div class="file-meta">Active resume: {active_resume_label}</div>

                <label for="roles">1. Roles to Apply For (comma-separated)</label>
                <input id="roles" type="text" value="{html.escape(str(prefs['roles_raw']), quote=True)}" required />

                <div class="grid-2">
                    <div>
                        <label for="ctc">2. Expected CTC (in LPA)</label>
                        <input id="ctc" type="number" step="0.5" value="{prefs['expected_ctc']}" required />
                    </div>
                    <div>
                        <label for="max_jobs">3. No. of Jobs (Max)</label>
                        <input id="max_jobs" type="number" min="1" max="50" value="{current_max}" required />
                    </div>
                </div>

                <label for="company_type">4. Preferred Company Type</label>
                <select id="company_type">{company_opts_html}</select>

                <label for="locations">5. Target Locations (comma-separated)</label>
                <input id="locations" type="text" value="{html.escape(str(prefs['locations_raw']), quote=True)}" required />

                <button type="submit" class="primary-btn" {btn_disabled}>
                    { "Fetching Jobs..." if is_running else "Start Session & Fetch Jobs" }
                </button>
            </form>
        </div>

        {loading_html}
        {todo_html}
        {failed_html}

        <div class="card">
            <h3 style="margin-top:0;">Live Execution Logs ({status_text})</h3>
            <div class="logs">{logs_html}</div>
        </div>
    </body>
    </html>
    """


@app.post("/start")
async def start_agent(
    request: Request,
    background_tasks: BackgroundTasks,
    roles_raw: str = Form(...),
    expected_ctc: float = Form(...),
    company_type: str = Form(...),
    locations_raw: str = Form(...),
    max_jobs: int = Form(10),
    resume_file: UploadFile | None = File(default=None),
):
    cookie_sid = request.cookies.get("job_agent_sid")
    sid, sess = get_or_create_session(cookie_sid)

    if not sess["is_running"]:
        saved_path = sess["prefs"].get("resume_path")
        saved_name = sess["prefs"].get("resume_filename", "Madhan_Mohan_Konam_SDE2_Resume-v2.docx")

        if resume_file and resume_file.filename:
            safe_name = os.path.basename(resume_file.filename)
            dest = os.path.join(UPLOAD_DIR, f"{sid}_{safe_name}")
            with open(dest, "wb") as buffer:
                shutil.copyfileobj(resume_file.file, buffer)
            saved_path = dest
            saved_name = safe_name

        sess["prefs"] = {
            "roles_raw": roles_raw,
            "expected_ctc": expected_ctc,
            "company_type": company_type,
            "locations_raw": locations_raw,
            "max_jobs": max_jobs,
            "resume_path": saved_path,
            "resume_filename": saved_name,
        }
        sess["matched"] = []
        sess["rejected"] = []
        sess["logs"] = []
        background_tasks.add_task(background_runner, sid)

    return {"status": "started", "sid": sid, "session": sess["prefs"]}