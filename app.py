"""
app.py - Resume & Cover Letter Studio (Streamlit UI)

Run:  streamlit run app.py
"""

import os

import pandas as pd
import streamlit as st

from resume_core import (
    analyze_jd,
    blocks_to_markdown,
    cover_letter_offline,
    keyword_report,
    letter_blocks,
    parse_resume,
    read_upload,
    render_docx,
    render_pdf,
    resume_blocks,
    tailor_offline,
    tailor_with_llm,
)

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_MIME = "application/pdf"

st.set_page_config(page_title="Resume & Cover Letter Studio", page_icon="📄", layout="wide")

st.markdown(
    """
    <style>
    .block-container { padding-top: 2rem; max-width: 1200px; }
    h1 { font-weight: 700; letter-spacing: -0.5px; }
    div[data-testid="stMetricValue"] { font-size: 1.6rem; }
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("Resume & Cover Letter Studio")
st.caption(
    "Upload your resume, paste the job description, and get a keyword-aligned resume "
    "and cover letter you can export as DOCX or PDF."
)

# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("Settings")
    engine = st.radio(
        "Rewrite engine",
        ["Offline (no API key)", "Claude API (stronger rewriting)"],
        help="Offline reorders and blends your real content. Claude API rewrites bullets and wording.",
    )
    is_offline = engine.startswith("Offline")
    api_key = st.text_input(
        "Anthropic API key",
        type="password",
        value=os.getenv("ANTHROPIC_API_KEY", ""),
        disabled=is_offline,
    )
    model = st.text_input(
        "Model",
        value=os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5"),
        disabled=is_offline,
    )
    st.caption("The key stays in memory for this session and is never saved to disk.")

# ---------------------------------------------------------------- inputs
left, right = st.columns(2)
with left:
    st.subheader("1. Your resume")
    upload = st.file_uploader("Upload PDF, DOCX or TXT", type=["pdf", "docx", "txt"])
    pasted = st.text_area(
        "Or paste resume text",
        height=180,
        placeholder="Paste your resume here if you don't have a file.",
    )

with right:
    st.subheader("2. Target role")
    title = st.text_input("Job title", placeholder="e.g. Data Analyst")
    company = st.text_input("Company (optional)")
    jd = st.text_area("Paste the job description", height=260)

generate = st.button("Generate tailored resume & cover letter", type="primary")

# ---------------------------------------------------------------- generation
if generate:
    resume_text = read_upload(upload) if upload else pasted
    if not resume_text.strip() or not jd.strip():
        st.error("Please provide both a resume and a job description.")
    elif not is_offline and not api_key:
        st.error("Enter an Anthropic API key in the sidebar, or switch to Offline mode.")
    else:
        with st.spinner("Analyzing your resume against the job description..."):
            try:
                jd_info = analyze_jd(jd)
                report = keyword_report(resume_text, jd_info)
                if is_offline:
                    parsed = parse_resume(resume_text)
                    resume = tailor_offline(parsed, jd_info, title)
                    cover = cover_letter_offline(resume, jd_info, title, company)
                    extras = {}
                else:
                    resume, extras = tailor_with_llm(
                        resume_text, jd, title, company, api_key, model
                    )
                    cover = extras.get("cover_letter", "")
                st.session_state["result"] = {
                    "resume": resume,
                    "cover": cover,
                    "extras": extras,
                    "report": report,
                    "gen": st.session_state.get("gen", 0) + 1,
                }
            except Exception as e:  # surface errors in the UI instead of crashing
                st.error(f"Something went wrong: {e}")

# ---------------------------------------------------------------- results
if "result" in st.session_state:
    r = st.session_state["result"]
    resume, report, extras = r["resume"], r["report"], r["extras"]

    tab_kw, tab_resume, tab_cover, tab_interview = st.tabs(
        ["Keyword analysis", "Tailored resume", "Cover letter", "Interview & outreach"]
    )

    # Keyword analysis
    with tab_kw:
        c1, c2, c3 = st.columns(3)
        c1.metric("JD skills detected", len(report["jd_skills"]))
        c2.metric("Already in your resume", len(report["matched"]))
        c3.metric("Keyword coverage", f"{report['coverage']}%")

        rows = (
            [{"Keyword": k, "Status": "Matched (emphasized)"} for k in report["matched"]]
            + [{"Keyword": k, "Status": "Missing (add only if true)"} for k in report["missing"]]
        )
        if rows:
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        else:
            st.info("No known skills were detected in the job description.")

        if report["terms"]:
            st.markdown("**Other important terms in the job description:** " + ", ".join(report["terms"]))
        if extras.get("unsupported_keywords"):
            st.markdown(
                "**Keywords the AI found but your resume does not support:** "
                + ", ".join(extras["unsupported_keywords"])
                + ". Add them only if they are genuinely part of your experience."
            )
        st.caption(
            "Golden rule: never add a keyword just to match. Recruiters and interviewers "
            "will ask about it."
        )

    # Resume preview
    with tab_resume:
        st.markdown(blocks_to_markdown(resume_blocks(resume)))
        if "[ADD METRIC]" in blocks_to_markdown(resume_blocks(resume)):
            st.info("Replace each [ADD METRIC] placeholder with a real number before sending.")

    # Cover letter (editable)
    with tab_cover:
        edited = st.text_area(
            "Edit your cover letter",
            value=r["cover"],
            height=420,
            key=f"cover_{r['gen']}",
        )

    # Interview & outreach (Claude mode only)
    with tab_interview:
        if not extras:
            st.info("Interview questions, recruiter review and outreach messages are available in Claude API mode.")
        else:
            verdict = extras.get("recruiter_review", {}).get("verdict", "")
            if verdict:
                st.subheader(f"Recruiter verdict: {verdict.upper()}")
                review = extras["recruiter_review"]
                for label, key in [("Strengths", "strengths"), ("Weaknesses", "weaknesses"),
                                   ("Quick fixes", "quick_fixes")]:
                    items = review.get(key, [])
                    if items:
                        st.markdown(f"**{label}**")
                        for item in items:
                            st.markdown(f"- {item}")

            st.subheader("Likely interview questions")
            for q in extras.get("interview_questions", []):
                st.markdown(
                    f"**[{q.get('category', '')}] {q.get('question', '')}**  \n"
                    f"_Strong answer includes:_ {q.get('strong_answer_includes', '')}"
                )

            st.subheader("Recruiter DM")
            st.code(extras.get("recruiter_dm", ""), language=None)
            st.subheader("Follow-up email")
            st.code(extras.get("follow_up_email", ""), language=None)

    # Downloads (uses the edited cover letter)
    st.divider()
    st.subheader("Downloads")
    base = (resume.get("name") or "candidate").strip().replace(" ", "_")
    resume_b = resume_blocks(resume)
    letter_b = letter_blocks(resume.get("name", ""), edited)

    d1, d2, d3, d4 = st.columns(4)
    d1.download_button("Resume (DOCX)", render_docx(resume_b), f"{base}_resume.docx", mime=DOCX_MIME)
    d2.download_button("Resume (PDF)", render_pdf(resume_b), f"{base}_resume.pdf", mime=PDF_MIME)
    d3.download_button("Cover letter (DOCX)", render_docx(letter_b), f"{base}_cover_letter.docx", mime=DOCX_MIME)
    d4.download_button("Cover letter (PDF)", render_pdf(letter_b), f"{base}_cover_letter.pdf", mime=PDF_MIME)
