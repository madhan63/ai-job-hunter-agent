import os
import json
import time
import asyncio
import urllib.parse
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
import httpx
from bs4 import BeautifulSoup
from openai import OpenAI
from pypdf import PdfReader

with open("profile_config.json", "r", encoding="utf-8") as f:
    CONFIG = json.load(f)

CANDIDATE = CONFIG["candidate"]
SEARCH = CONFIG["search_preferences"]

GEMINI_KEY = os.getenv("GEMINI_API_KEY")
if GEMINI_KEY:
    client = OpenAI(
        api_key=GEMINI_KEY,
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )
    LLM_MODEL = os.getenv("LLM_MODEL", "gemini-3.1-flash-lite")
else:
    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")

APPLIED_STORE_FILE = "applied_jobs.json"

DEFAULT_RESUME_SUMMARY = """
Madhan Mohan Konam | 5 YOE | SDE II Full-Stack Software Engineer
Current: DBS Tech India (Dec 2024 - Present) | Previous: Temenos (Aug 2021 - Dec 2024)
Core Stack: Java (8, 17), Spring Boot (Spring 6), Jakarta EE, Microservices, Angular, TypeScript, Python, Node.js
Databases & DevOps: MySQL, MariaDB, MongoDB, Redis, Docker, Jenkins CI/CD, JBoss (7, 8), Linux
Domain & AI: Finacle Core Banking, Temenos T24, Temenos Infinity, Mortgage Loans (Singapore & Hong Kong), GenAI Document Processing APIs (cut turnaround from days to minutes).
Awards: DBS Super Techie Award (2025 & 2026), Temenos T-Star Awards.
Education: B.Tech CSE, CMR College of Engineering and Technology (2017-2021), CGPA 8.4/10.
Notice Period: 60 days (2 months).
"""

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
}


def extract_resume_text(file_path: str | None) -> str:
    """Extracts text from a .pdf, .docx, .md, or .txt resume file; falls back to DEFAULT_RESUME_SUMMARY."""
    if not file_path or not os.path.exists(file_path):
        return DEFAULT_RESUME_SUMMARY

    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext == ".pdf":
            reader = PdfReader(file_path)
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
            extracted = "\n".join(p for p in pages if p).strip()
            return extracted[:4500] if extracted else DEFAULT_RESUME_SUMMARY

        if ext == ".docx":
            with zipfile.ZipFile(file_path) as zf:
                xml_content = zf.read("word/document.xml")
            tree = ET.fromstring(xml_content)
            ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            paragraphs = []
            for p in tree.findall(".//w:p", ns):
                texts = [t.text for t in p.findall(".//w:t", ns) if t.text]
                if texts:
                    paragraphs.append("".join(texts))
            extracted = "\n".join(paragraphs).strip()
            return extracted[:4500] if extracted else DEFAULT_RESUME_SUMMARY

        if ext in (".md", ".txt"):
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                extracted = f.read().strip()
            return extracted[:4500] if extracted else DEFAULT_RESUME_SUMMARY
    except Exception:
        pass

    return DEFAULT_RESUME_SUMMARY


def load_applied_urls() -> set[str]:
    if os.path.exists(APPLIED_STORE_FILE):
        try:
            with open(APPLIED_STORE_FILE, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except Exception:
            return set()
    return set()


def save_applied_urls(urls: set[str]):
    with open(APPLIED_STORE_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(list(urls)), f, indent=2)


async def fetch_linkedin_guest_jobs(role: str, location: str, hours_old: int = 24) -> list[dict]:
    seconds = hours_old * 3600
    q = urllib.parse.quote(role)
    loc = urllib.parse.quote(location)
    url = f"https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords={q}&location={loc}&f_TPR=r{seconds}&start=0"
    jobs = []
    async with httpx.AsyncClient(headers=HEADERS, timeout=20.0, follow_redirects=True) as http:
        resp = await http.get(url)
        if resp.status_code != 200:
            raise RuntimeError(f"LinkedIn search returned HTTP {resp.status_code}")
        soup = BeautifulSoup(resp.text, "html.parser")
        for card in soup.select("li"):
            title_el = card.select_one("h3.base-search-card__title")
            comp_el = card.select_one("h4.base-search-card__subtitle")
            link_el = card.select_one("a.base-card__full-link")
            if title_el and comp_el and link_el:
                job_url = link_el["href"].split("?")[0]
                jobs.append({
                    "title": title_el.get_text(strip=True),
                    "company": comp_el.get_text(strip=True),
                    "location": location,
                    "job_url": job_url,
                    "source": "LinkedIn"
                })
    return jobs


async def fetch_job_description(job_url: str) -> str:
    try:
        async with httpx.AsyncClient(headers=HEADERS, timeout=15.0, follow_redirects=True) as http:
            resp = await http.get(job_url)
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, "html.parser")
                desc_el = soup.select_one("div.show-more-less-html__markup") or soup.body
                if desc_el:
                    return desc_el.get_text(" ", strip=True)[:3200]
    except Exception:
        pass
    return ""


async def fetch_todays_jobs(
    roles: list[str],
    locations: list[str],
    target_limit: int = 10,
    log_callback=print,
) -> list[dict]:
    seen_urls = set()
    unique_jobs = []
    per_query = max(15, target_limit)
    for role in roles:
        for loc in locations:
            if len(unique_jobs) >= target_limit * 2:
                break
            log_callback(f"[FETCH] Searching '{role}' in '{loc}' (last {SEARCH['hours_old']}h)...")
            try:
                batch = await fetch_linkedin_guest_jobs(role, loc, SEARCH["hours_old"])
                for job in batch[:per_query]:
                    if job["job_url"] not in seen_urls:
                        seen_urls.add(job["job_url"])
                        unique_jobs.append(job)
            except Exception as e:
                log_callback(f"[WARN] Search error for '{role}' in '{loc}': {e}")
            await asyncio.sleep(1.5)
    return unique_jobs


def format_friendly_error(err: Exception) -> str:
    msg = str(err)
    if "429" in msg or "RESOURCE_EXHAUSTED" in msg or "rate" in msg.lower():
        if "credits" in msg.lower() or "billing" in msg.lower():
            return "API Billing/Quota Exhausted (429): No credits remaining on active API key."
        return "Rate Limit Hit (429): Too many requests per minute to LLM API."
    if "401" in msg or "403" in msg or "API_KEY" in msg:
        return "Authentication Failed (401/403): Invalid or missing GEMINI_API_KEY / OPENAI_API_KEY."
    return f"API/Parsing Error: {msg[:180]}"


def score_job_with_ai_retry(
    title: str,
    company: str,
    description: str,
    session_prefs: dict,
    resume_text: str,
    max_retries: int = 2,
) -> dict:
    prompt = f"""
    Evaluate this job for the candidate based on BOTH their resume and their active session preferences.
    Return ONLY valid JSON with keys:
    - "score": integer 0-100 (penalize heavily if company type clearly mismatches preference or if role is way below/above candidate experience / expected CTC)
    - "reason": 1-sentence explanation referencing role fit, company type, and compensation alignment
    - "cover_note": 2-sentence tailored pitch mentioning expected CTC ({session_prefs['expected_ctc']} LPA) and relevant experience

    Candidate Resume:
    {resume_text}

    Active Session Preferences:
    - Target Role(s): {session_prefs['roles_raw']}
    - Expected CTC: {session_prefs['expected_ctc']} LPA
    - Preferred Company Type: {session_prefs['company_type']}
    - Preferred Locations: {session_prefs['locations_raw']}

    Job Title: {title}
    Company: {company}
    Description: {description if description else "Evaluate based on title, company type, and market compensation standards."}
    """
    last_err = None
    for attempt in range(max_retries + 1):
        try:
            resp = client.chat.completions.create(
                model=LLM_MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
            )
            raw = resp.choices[0].message.content.strip()
            if raw.startswith("```"):
                raw = raw.strip("`")
                if raw.startswith("json"):
                    raw = raw[4:].strip()
            return json.loads(raw)
        except Exception as e:
            last_err = e
            if ("429" in str(e) or "RESOURCE_EXHAUSTED" in str(e)) and attempt < max_retries:
                time.sleep(8 * (attempt + 1))
                continue
            raise last_err


async def run_daily_pipeline(session_prefs: dict, log_callback=print) -> dict:
    roles = [r.strip() for r in session_prefs["roles_raw"].split(",") if r.strip()]
    locations = [l.strip() for l in session_prefs["locations_raw"].split(",") if l.strip()]
    max_jobs = int(session_prefs.get("max_jobs", 10))
    resume_path = session_prefs.get("resume_path") or CANDIDATE.get("resume_path")
    resume_text = extract_resume_text(resume_path)

    log_callback(f"=== Session Started ({datetime.now().strftime('%Y-%m-%d %H:%M')}) ===")
    log_callback(f"Resume Source: {resume_path if resume_path and os.path.exists(resume_path) else 'Built-in Profile Summary'}")
    log_callback(
        f"Filters -> Roles: {roles} | CTC: {session_prefs['expected_ctc']} LPA | "
        f"Company: {session_prefs['company_type']} | Locations: {locations} | Max Jobs: {max_jobs}"
    )

    jobs = await fetch_todays_jobs(
        roles=roles,
        locations=locations,
        target_limit=max_jobs,
        log_callback=log_callback,
    )
    if not jobs:
        log_callback("No new jobs found in the last 24 hours for those filters.")
        return {"matched": [], "rejected": []}

    jobs = jobs[:max_jobs]
    log_callback(f"Evaluating {len(jobs)} unique postings (Max Jobs: {max_jobs}) with AI...")
    applied_urls = load_applied_urls()
    matched = []
    rejected = []
    min_score = SEARCH.get("min_match_score", 75)

    for idx, job in enumerate(jobs, start=1):
        title = job["title"]
        company = job["company"]
        url = job["job_url"]
        desc = await fetch_job_description(url)

        try:
            eval_res = await asyncio.to_thread(
                score_job_with_ai_retry, title, company, desc, session_prefs, resume_text
            )
            score = int(eval_res.get("score", 0))
            reason = eval_res.get("reason", "")

            if score >= min_score:
                log_callback(f"[{idx}/{len(jobs)}] MATCH ({score}%): {title} @ {company}")
                matched.append({
                    "title": title,
                    "company": company,
                    "location": job.get("location", ""),
                    "score": score,
                    "reason": reason,
                    "url": url,
                    "cover_note": eval_res.get("cover_note", ""),
                    "applied": url in applied_urls
                })
            else:
                fail_reason = f"Low Match Score ({score}% < {min_score}%): {reason}"
                log_callback(f"[{idx}/{len(jobs)}] SKIPPED ({score}%): {title} @ {company} — {reason}")
                rejected.append({
                    "title": title,
                    "company": company,
                    "location": job.get("location", ""),
                    "url": url,
                    "status": "Not Matched",
                    "detail": fail_reason
                })
        except Exception as e:
            friendly = format_friendly_error(e)
            log_callback(f"[{idx}/{len(jobs)}] FAILED: {title} @ {company} -> {friendly}")
            rejected.append({
                "title": title,
                "company": company,
                "location": job.get("location", ""),
                "url": url,
                "status": "Evaluation Error",
                "detail": friendly
            })

        await asyncio.sleep(4.2)

    matched.sort(key=lambda x: x["score"], reverse=True)
    matched = matched[:max_jobs]

    report_file = f"jobs_report_{datetime.now().strftime('%Y%m%d_%H%M')}.json"
    with open(report_file, "w", encoding="utf-8") as f:
        json.dump({"matched": matched, "rejected": rejected}, f, indent=2)
    log_callback(f"Completed: {len(matched)} shortlisted, {len(rejected)} skipped/failed. Saved to {report_file}.")

    return {"matched": matched, "rejected": rejected}