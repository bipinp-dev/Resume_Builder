"""
resume_core.py
Engine for the Resume & Cover Letter Studio.

Offline mode (default, no API key):
  - parses the resume into sections
  - extracts keywords from the job description
  - puts matched skills first, reorders entries/bullets by relevance
  - builds a template cover letter from your real bullets
  - reports missing keywords so you can add them ONLY if they are true

Claude mode (optional, needs ANTHROPIC_API_KEY):
  - real rewriting of summary and bullets (action + task + result)
  - tailored cover letter, interview questions, recruiter review, DM and follow-up email
  - strict rules against inventing facts
"""

import html
import io
import json
import re
from collections import Counter

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

STOPWORDS = set("""
a an the and or of to in for on with at by from as is are be been being will would
should can could this that these those we you your our their they it its have has had
not but if into about across over under per via etc who which what when where how all
any each more most other such there than then also using use used work working role
team teams experience years year strong ability skills skill including include
looking join make help must need etc good great new just like only very well able
across within without candidate position company opportunity responsibilities
requirements qualifications preferred required plus least
""".split())

KNOWN_SKILLS = [
    "python", "java", "javascript", "typescript", "c++", "c#", "sql", "bash", "scala",
    "react", "angular", "vue", "node.js", "django", "flask", "fastapi", "spring",
    "aws", "azure", "gcp", "docker", "kubernetes", "terraform", "ci/cd", "git", "linux",
    "rest api", "graphql", "machine learning", "deep learning", "nlp", "computer vision",
    "data analysis", "data visualization", "data engineering", "etl", "pandas", "numpy",
    "scikit-learn", "tableau", "power bi", "excel", "spark", "hadoop", "kafka",
    "postgresql", "mysql", "mongodb", "redis", "snowflake", "airflow",
    "agile", "scrum", "jira", "project management", "stakeholder management",
    "communication", "leadership", "teamwork", "problem solving", "customer service",
    "sales", "marketing", "seo", "figma", "ux", "accounting", "financial analysis",
    "budgeting", "cybersecurity", "networking", "testing", "qa", "selenium",
    "automation", "salesforce", "sap", "crm", "html", "css", "photoshop",
    "microsoft office", "google analytics", "statistics", "forecasting",
]

SECTION_ALIASES = {
    "summary": ["summary", "profile", "professional summary", "objective", "about me", "about"],
    "skills": ["skills", "technical skills", "core skills", "core competencies",
               "competencies", "key skills", "tools", "tools & technologies"],
    "experience": ["experience", "work experience", "employment", "professional experience",
                   "employment history", "work history"],
    "internship": ["internship", "internships", "internship experience"],
    "apprenticeship": ["apprenticeship", "apprenticeships", "apprenticeship experience"],
    "projects": ["projects", "personal projects", "independent projects", "academic projects",
                 "side projects", "key projects"],
    "education": ["education", "academic background"],
    "certifications": ["certifications", "certificates", "licenses", "licences",
                       "awards", "achievements"],
}

SECTION_TITLES = {
    "experience": "Professional Experience",
    "internship": "Internships",
    "apprenticeship": "Apprenticeships",
    "projects": "Independent Projects",
    "education": "Education",
    "certifications": "Certifications & Awards",
}

SECTION_ORDER = ["experience", "internship", "apprenticeship", "projects",
                 "education", "certifications"]

BULLET_RE = re.compile(r"^\s*[-•*▪●◦]\s*")

# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def has_term(text_lower: str, term: str) -> bool:
    """Whole-term, case-insensitive match (so 'java' does not match 'javascript')."""
    pattern = r"(?<!\w)" + re.escape(term.lower()) + r"(?!\w)"
    return re.search(pattern, text_lower) is not None


def sentence(s: str) -> str:
    s = s.strip()
    if not s:
        return s
    return s if s[-1] in ".!?" else s + "."


def read_upload(uploaded_file) -> str:
    """Extract plain text from a Streamlit UploadedFile (PDF, DOCX or TXT)."""
    name = uploaded_file.name.lower()
    data = uploaded_file.getvalue()
    if name.endswith(".pdf"):
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    if name.endswith(".docx"):
        from docx import Document
        doc = Document(io.BytesIO(data))
        lines = []
        for p in doc.paragraphs:
            if not p.text.strip():
                continue
            if p.style is not None and p.style.name.lower().startswith("list"):
                lines.append("- " + p.text.strip())
            else:
                lines.append(p.text.strip())
        return "\n".join(lines)
    return data.decode("utf-8", errors="ignore")


# ---------------------------------------------------------------------------
# Job description analysis
# ---------------------------------------------------------------------------

def analyze_jd(jd_text: str) -> dict:
    t = jd_text.lower()
    skills = [s for s in KNOWN_SKILLS if has_term(t, s)]
    words = [w.strip(".-") for w in re.findall(r"[a-z][a-z0-9+#.\-]{2,}", t)]
    words = [w for w in words if len(w) > 3 and w not in STOPWORDS]
    counts = Counter(words)
    terms = [w for w, c in counts.most_common(40) if c >= 2 and w not in skills][:12]
    return {"skills": skills, "terms": terms}


def keyword_report(resume_text: str, jd_info: dict) -> dict:
    full = resume_text.lower()
    matched = [s for s in jd_info["skills"] if has_term(full, s)]
    missing = [s for s in jd_info["skills"] if s not in matched]
    coverage = round(100 * len(matched) / len(jd_info["skills"])) if jd_info["skills"] else 0
    return {
        "jd_skills": jd_info["skills"],
        "matched": matched,
        "missing": missing,
        "terms": jd_info["terms"],
        "coverage": coverage,
    }


# ---------------------------------------------------------------------------
# Resume parsing
# ---------------------------------------------------------------------------

def classify_header(line: str):
    if len(line) > 45:
        return None
    t = line.strip().rstrip(":").strip().lower()
    for key, names in SECTION_ALIASES.items():
        if t in names:
            return key
    return None


def split_skills(lines):
    items = []
    for line in lines:
        for part in re.split(r"[,;|•]", BULLET_RE.sub("", line)):
            p = part.strip()
            if p and p not in items:
                items.append(p)
    return items


def to_entries(lines):
    """Non-bullet lines start a new entry (job, project, degree); bullets belong to it."""
    entries = []
    for line in lines:
        if BULLET_RE.match(line):
            text = BULLET_RE.sub("", line).strip()
            if not entries:
                entries.append({"heading": "", "bullets": []})
            entries[-1]["bullets"].append(text)
        else:
            entries.append({"heading": line, "bullets": []})
    return entries


def parse_resume(text: str) -> dict:
    header, sections, current = [], {}, None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        key = classify_header(line)
        if key:
            current = key
            sections.setdefault(key, [])
            continue
        if current is None:
            header.append(line)
        else:
            sections[current].append(line)

    skill_lines = sections.pop("skills", [])
    summary_lines = sections.pop("summary", [])
    return {
        "name": header[0] if header else "",
        "contact": " | ".join(header[1:]),
        "summary": " ".join(summary_lines),
        "skills": split_skills(skill_lines),
        "sections": {k: to_entries(v) for k, v in sections.items()},
        "full_text": text,
    }


# ---------------------------------------------------------------------------
# Offline tailoring (no API key)
# ---------------------------------------------------------------------------

def tailor_offline(parsed: dict, jd_info: dict, title: str = "") -> dict:
    """Reorder and blend using only what the resume already contains."""
    full = parsed["full_text"].lower()
    jd_all = jd_info["skills"] + jd_info["terms"]
    matched = [s for s in jd_info["skills"] if has_term(full, s)]

    def score(text: str) -> int:
        t = text.lower()
        return sum(1 for k in jd_all if has_term(t, k))

    # Skills that match the JD come first.
    skills = sorted(parsed["skills"], key=lambda s: 0 if score(s) else 1)
    if not skills:
        skills = matched

    # Entries and bullets ordered by relevance to the job.
    sections = []
    for key in SECTION_ORDER:
        entries = parsed["sections"].get(key)
        if not entries:
            continue
        for e in entries:
            e["bullets"] = sorted(e["bullets"], key=lambda b: -score(b))
        entries = sorted(
            entries,
            key=lambda e: -score(e["heading"] + " " + " ".join(e["bullets"])),
        )
        sections.append({"key": key, "title": SECTION_TITLES[key], "entries": entries})

    # Summary: lead with matched evidence, keep the original text.
    summary = parsed["summary"]
    if matched:
        lead = f"{title} with experience in " if title else "Professional with experience in "
        lead_sentence = lead + ", ".join(matched[:4]) + "."
        summary = lead_sentence + (" " + summary if summary else "")

    return {
        "name": parsed["name"],
        "contact": parsed["contact"],
        "summary": summary,
        "skills": skills,
        "sections": sections,
    }


def cover_letter_offline(resume: dict, jd_info: dict, title: str, company: str) -> str:
    jd_all = jd_info["skills"] + jd_info["terms"]
    all_text = " ".join(resume["skills"] + [resume["summary"]]).lower()

    bullets = []
    for sec in resume["sections"]:
        for e in sec["entries"]:
            bullets += e["bullets"]
            all_text += " " + " ".join(e["bullets"]).lower()

    ranked = sorted(bullets, key=lambda b: -sum(has_term(b.lower(), k) for k in jd_all))
    top = [sentence(b) for b in ranked[:2]]
    matched = [s for s in jd_info["skills"] if has_term(all_text, s)]

    role = f"the {title} role" if title else "this role"
    where = f" at {company}" if company else ""
    skills_line = ", ".join(matched[:4]) if matched else "the core requirements of this role"

    p1 = (f"I am excited to apply for {role}{where}. My experience with {skills_line} "
          "lines up well with what you are looking for, and I would welcome the chance "
          "to contribute to your team.")
    p2 = ("Some of my most relevant work: " + " ".join(top)) if top else ""
    p3 = ("I am drawn to this opportunity because it builds on the skills I have been "
          "developing, and I would be glad to discuss how I can help. Thank you for your "
          "time and consideration.")
    closing = f"Sincerely,\n{resume['name']}".rstrip()

    paragraphs = ["Dear Hiring Manager,", p1]
    if p2:
        paragraphs.append(p2)
    paragraphs += [p3, closing]
    return "\n\n".join(paragraphs)


# ---------------------------------------------------------------------------
# Claude API mode (optional)
# ---------------------------------------------------------------------------

RULES = """You are an expert resume writer and recruiter. Rewrite the candidate's resume for the target job.

Hard rules:
1. Use ONLY facts that appear in the resume. Never invent employers, titles, dates, degrees, certifications, tools, projects, or numbers.
2. Weave job-description keywords into the skills, summary, and bullets ONLY where the candidate's existing experience supports them. Relevant keywords the resume does not support go in "unsupported_keywords" instead.
3. Rewrite each bullet as: strong action verb + task + result. If the result is not stated in the resume, end the bullet with [ADD METRIC] instead of guessing a number.
4. Keep every section and entry from the original. Order entries and bullets by relevance to the job.
5. Summary: 2-3 sentences, ATS-friendly, no first person.
6. Cover letter: 3-4 short paragraphs, natural and specific, about 250-320 words, built only from real achievements. Start with "Dear Hiring Manager," and end with "Sincerely," on its own line followed by the candidate's name.
7. Also produce 10 likely interview questions (mix of technical, behavioral, culture fit), a recruiter review, a recruiter DM, and a follow-up email.

Return ONLY valid JSON. No preamble, no markdown fences. Schema:
{
  "name": "string",
  "contact": "string, single line separated by |",
  "summary": "string",
  "skills": ["string"],
  "sections": [{"key": "experience | internship | apprenticeship | projects | education | certifications", "title": "string", "entries": [{"heading": "string", "bullets": ["string"]}]}],
  "unsupported_keywords": ["string"],
  "cover_letter": "string",
  "interview_questions": [{"category": "technical | behavioral | culture fit", "question": "string", "strong_answer_includes": "string"}],
  "recruiter_review": {"verdict": "shortlist | maybe | reject", "strengths": ["string"], "weaknesses": ["string"], "quick_fixes": ["string"]},
  "recruiter_dm": "string",
  "follow_up_email": "string"
}
"""


def tailor_with_llm(resume_text, jd_text, title, company, api_key, model):
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    prompt = (
        RULES
        + f"\nTARGET ROLE: {title or 'not specified'}\nCOMPANY: {company or 'not specified'}"
        + f"\n\nJOB DESCRIPTION:\n{jd_text}\n\nCANDIDATE RESUME:\n{resume_text}"
    )
    msg = client.messages.create(
        model=model,
        max_tokens=6000,
        messages=[{"role": "user", "content": prompt}],
    )
    raw = "".join(getattr(b, "text", "") for b in msg.content).strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    data = json.loads(raw)

    resume = {
        "name": data.get("name", ""),
        "contact": data.get("contact", ""),
        "summary": data.get("summary", ""),
        "skills": data.get("skills", []),
        "sections": [
            {
                "key": s.get("key", ""),
                "title": s.get("title") or SECTION_TITLES.get(s.get("key", ""), "Other"),
                "entries": s.get("entries", []),
            }
            for s in data.get("sections", [])
        ],
    }
    return resume, data


# ---------------------------------------------------------------------------
# Document blocks and export (DOCX / PDF)
# ---------------------------------------------------------------------------

def resume_blocks(r: dict):
    blocks = [("title", r.get("name") or "Resume")]
    if r.get("contact"):
        blocks.append(("contact", r["contact"]))
    if r.get("summary"):
        blocks += [("heading", "Professional Summary"), ("para", r["summary"])]
    if r.get("skills"):
        blocks += [("heading", "Skills"), ("para", "  •  ".join(r["skills"]))]
    for sec in r.get("sections", []):
        blocks.append(("heading", sec["title"]))
        for e in sec["entries"]:
            if e.get("heading"):
                blocks.append(("sub", e["heading"]))
            blocks += [("bullet", b) for b in e.get("bullets", [])]
    return blocks


def letter_blocks(name: str, text: str):
    blocks = [("title", name or "Cover Letter")]
    for para in [p.strip() for p in text.split("\n\n") if p.strip()]:
        blocks.append(("para", para))
    return blocks


def blocks_to_markdown(blocks) -> str:
    out = []
    for kind, text in blocks:
        if kind == "title":
            out.append(f"# {text}")
        elif kind == "contact":
            out.append(f"*{text}*")
        elif kind == "heading":
            out.append(f"### {text}")
        elif kind == "sub":
            out.append(f"**{text}**")
        elif kind == "bullet":
            out.append(f"- {text}")
        else:
            out.append(text)
    return "\n\n".join(out)


def render_docx(blocks) -> bytes:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(10.5)
    for kind, text in blocks:
        if kind == "title":
            doc.add_heading(text, level=0)
        elif kind == "heading":
            doc.add_heading(text, level=2)
        elif kind == "bullet":
            doc.add_paragraph(text, style="List Bullet")
        elif kind == "sub":
            p = doc.add_paragraph()
            p.add_run(text).bold = True
        elif kind == "contact":
            doc.add_paragraph(text)
        else:
            doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def render_pdf(blocks) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph

    ss = getSampleStyleSheet()
    styles = {
        "title": ParagraphStyle("title", parent=ss["Title"], fontSize=18, spaceAfter=4),
        "contact": ParagraphStyle("contact", parent=ss["Normal"], alignment=1, fontSize=9, spaceAfter=6),
        "heading": ParagraphStyle("heading", parent=ss["Heading2"], fontSize=12, spaceBefore=8, spaceAfter=3),
        "sub": ParagraphStyle("sub", parent=ss["Normal"], fontName="Helvetica-Bold", spaceAfter=1),
        "bullet": ParagraphStyle("bullet", parent=ss["Normal"], leftIndent=12, bulletIndent=2,
                                 spaceAfter=1, leading=13),
        "para": ParagraphStyle("para", parent=ss["Normal"], spaceAfter=6, leading=14),
    }
    flow = []
    for kind, text in blocks:
        safe = html.escape(text)
        if kind == "bullet":
            flow.append(Paragraph(safe, styles["bullet"], bulletText="•"))
        else:
            flow.append(Paragraph(safe, styles.get(kind, styles["para"])))

    buf = io.BytesIO()
    SimpleDocTemplate(
        buf, pagesize=A4,
        leftMargin=18 * mm, rightMargin=18 * mm,
        topMargin=15 * mm, bottomMargin=15 * mm,
    ).build(flow)
    return buf.getvalue()
