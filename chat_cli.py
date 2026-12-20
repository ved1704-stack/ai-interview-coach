"""Terminal client to test the interview loop (text only; the web app at http://127.0.0.1:8000 is the full
experience). Start the server first (uvicorn app.main:app --port 8000), then run:  python chat_cli.py
It signs in as a guest, so sessions show up on that guest's dashboard only.

Setup flow (a normal file-chooser window opens, nothing to type):
  1. Resume: choose your resume PDF in the window that opens.
  2. Job description: choose a PDF/DOCX/TXT file, or say 'n' if you don't have one.
  3. If there is no JD (skipped, cancelled, or unreadable), you SELECT the role yourself from a list."""
import os
from typing import Optional

import httpx

BASE = os.getenv("COACH_URL", "http://127.0.0.1:8000")
client = httpx.Client(base_url=BASE, timeout=180)
UPLOADS: dict = {}          # filenames + resume_token from the parse calls, passed on to /api/interview/start


def sign_in() -> None:
    token = client.post("/api/auth/guest").json()["token"]
    client.headers["Authorization"] = f"Bearer {token}"

ROLES = ["Data Analyst", "Data Scientist", "Machine Learning Engineer",
         "Software Engineer (Backend)", "Frontend Developer"]

SAMPLE_RESUME = {
    "name": "Test Candidate",
    "skills": ["Python", "SQL", "Pandas", "Scikit-learn", "Machine Learning"],
    "projects": [{
        "title": "Customer Churn Prediction",
        "tech": ["Python", "Scikit-learn", "Pandas"],
        "description": "Built a model to predict which telecom customers will leave.",
        "claimed_impact": "improved accuracy by 12%",
    }],
    "experience": [{"role": "Data Analyst Intern", "company": "ABC Analytics", "duration": "3 months",
                    "highlights": ["Built SQL dashboards", "Cleaned sales datasets"]}],
    "education": ["B.Tech Computer Science"],
    "inferred_role": "Data Analyst",
}


def _clean_path(raw: str) -> str:
    return raw.strip().strip('"').strip("'")          # Windows "Copy as path" adds quotes


def _error_text(r: httpx.Response) -> str:
    try:
        detail = r.json().get("detail")
        return detail.get("message", str(detail)) if isinstance(detail, dict) else str(detail)
    except Exception:
        return r.text[:200]


def _upload(endpoint: str, path: str) -> Optional[dict]:
    if not os.path.isfile(path):
        print(f"  File not found: {path}")
        return None
    with open(path, "rb") as f:
        r = client.post(endpoint, files={"file": (os.path.basename(path), f)})
    if r.status_code != 200:
        print(f"  Could not read it: {_error_text(r)}")
        return None
    out = r.json()
    UPLOADS[endpoint] = out
    return out.get("data", out)


def show_resume(resume: dict, is_sample: bool) -> None:
    """Always print which resume the interview is based on, so nothing is hidden."""
    projects = [p.get("title", "") for p in resume.get("projects", [])]
    print("\n  Interview will be based on this resume:")
    print(f"    name     : {resume.get('name') or '(not found)'}")
    print(f"    skills   : {', '.join(resume.get('skills', [])[:10]) or '(none found)'}")
    print(f"    projects : {', '.join(projects) or '(none found)'}")
    if is_sample:
        print("    NOTE: this is the built-in SAMPLE resume, so questions will be about this test profile, not you.")


def pick_file(title: str, filetypes) -> str:
    """Opens the normal Windows/Mac/Linux file-chooser window. Returns "" if the user cancels.
    If no window can be opened (e.g. over SSH), falls back to typing the path."""
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)       # keep the window in front of the terminal
        root.focus_force()
        path = filedialog.askopenfilename(title=title, filetypes=filetypes)
        root.destroy()
        return path or ""
    except Exception:
        return _clean_path(input(f"{title} - no file window available, type the file path (Enter to cancel): "))


def _wants_sample(prompt: str) -> bool:
    return input(prompt).strip().lower() == "sample"


def load_resume() -> dict:
    print("\nA window will open. Choose your resume (PDF).")
    while True:
        path = pick_file("Choose your resume (PDF)", [("PDF files", "*.pdf")])
        if not path:
            if _wants_sample("No file selected. Press Enter to choose again, or type 'sample' to use the built-in test resume: "):
                show_resume(SAMPLE_RESUME, is_sample=True)
                return SAMPLE_RESUME
            continue
        print(f"  Selected: {os.path.basename(path)}")
        data = _upload("/api/resume/parse", path)
        if data is not None:
            show_resume(data, is_sample=False)
            return data
        if _wants_sample("Press Enter to choose another file, or type 'sample' to use the built-in test resume: "):
            show_resume(SAMPLE_RESUME, is_sample=True)
            return SAMPLE_RESUME


def load_jd() -> Optional[dict]:
    if input("\nDo you have a job description file to upload? (y/n) [y]: ").strip().lower() == "n":
        return None
    print("A window will open. Choose the job description (PDF, DOCX or TXT).")
    path = pick_file("Choose the job description", [("Job description", "*.pdf *.docx *.txt"), ("All files", "*.*")])
    if not path:
        print("  No file selected, so you will choose a role instead.")
        return None
    print(f"  Selected: {os.path.basename(path)}")
    data = _upload("/api/jd/parse-file", path)
    if data is not None:
        print(f"  JD parsed: {data.get('job_title') or 'untitled role'} | required skills: {data.get('required_skills')}")
    return data


def pick_role() -> str:
    print("\nNo job description, so choose the role you want to practice for:")
    for i, name in enumerate(ROLES, start=1):
        print(f"  {i}. {name}")
    print("  Or type your own role (e.g. 'Cloud Engineer').")
    choice = input(f"Your choice [1]: ").strip()
    if not choice:
        return ROLES[0]
    if choice.isdigit() and 1 <= int(choice) <= len(ROLES):
        return ROLES[int(choice) - 1]
    return choice


def main():
    sign_in()
    level = (input("Level (beginner/medium/real) [beginner]: ").strip() or "beginner").lower()
    quick = input("Quick mode, 3 questions? (y/n) [y]: ").strip().lower() != "n"
    resume = load_resume()
    jd = load_jd()
    role = "" if jd else pick_role()

    rp, jp = UPLOADS.get("/api/resume/parse", {}), UPLOADS.get("/api/jd/parse-file", {})
    body = {"resume": resume, "jd": jd, "role": role, "level": level, "quick": quick, "mode": "text",
            "resume_token": rp.get("resume_token") or "", "resume_filename": rp.get("filename") or "sample resume",
            "jd_filename": jp.get("filename") or ""}
    r = client.post("/api/interview/start", json=body)
    if r.status_code != 200:
        print("Start failed:", r.status_code, r.text)
        return
    d = r.json()
    sid = d["session_id"]
    print(f"\n[plan stats: {d['plan_stats']} | setup {d['setup_seconds']}s]")
    print(f"\nInterviewer (Q{d['question_number']}/{d['total_questions']}, {d['round']}): {d['message']}")
    while True:
        ans = input("\nYou (type 'quit' to stop): ")
        if ans.strip().lower() in {"quit", "exit"}:
            break
        r = client.post("/api/interview/answer", json={"session_id": sid, "answer": ans})
        if r.status_code != 200:
            print("Error:", r.status_code, r.text)
            break
        d = r.json()
        dbg = d["debug"]
        print(f"\nInterviewer [{d['type']}] (Q{d['question_number']}/{d['total_questions']}): {d['message']}")
        print(f"   class={dbg.get('classification')} | coverage={dbg.get('coverage')} | verdicts={dbg.get('verdict_counts')}")
        print(f"   action={dbg.get('action')} | depth={dbg.get('depth')} | timings={dbg.get('timings')}")
        if dbg.get("incorrect_statements"):
            print(f"   incorrect: {dbg['incorrect_statements']}")
        if dbg.get("vague_claims"):
            print(f"   vague: {dbg['vague_claims']}")
        if d["type"] == "finished":
            print("\nScoring in the background. Report:", f"{BASE}/api/sessions/{sid}/report.md "
                  "(or open the web app as this guest).")
            return
    client.post(f"/api/interview/{sid}/end")


if __name__ == "__main__":
    main()