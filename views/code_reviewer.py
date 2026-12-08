"""LearnAI AI Code Reviewer — static review of student Python code.

NEVER executes submitted code: no eval/exec/subprocess/code_runner.
Validation is ast.parse only; analysis is a Gemini text call.
Independent of assignments, submissions and grading.
"""

import ast
import html
import re

import streamlit as st

from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.config import get_config_value
from utils.ai_provider import call_gemini

apply_custom_theme()
render_sidebar_header()

MAX_CODE_CHARS = 20000

REVIEW_SYSTEM = """You are LearnAI's AI Code Reviewer for beginner Python students.
Review the submitted code STATICALLY — you cannot run it.
Respond in markdown with exactly these sections:
## Issues
Bullet list of syntax, logic and code-quality issues. For each, give the
line number when possible and explain the problem in simple language.
## Corrected code
One ```python fenced block with a corrected version (only if fixes are
needed; otherwise write "No changes needed").
## Explanations
Short plain-language explanation of each correction.
## Suggestions
2-4 concrete improvement suggestions (readability, naming, efficiency).
Rules: never claim the code runs correctly; label everything as a
suggestion, not a guaranteed solution; do not invent line numbers."""


def _ast_check(code: str) -> list[str]:
    """Return human-readable syntax problems via ast.parse (no execution)."""
    problems = []
    try:
        ast.parse(code)
    except SyntaxError as exc:
        problems.append(
            f"SyntaxError on line {exc.lineno or '?'}: {exc.msg}"
        )
    except (ValueError, MemoryError, RecursionError) as exc:
        problems.append(f"Code could not be parsed: {exc}")
    return problems


def _extract_corrected(review_md: str) -> tuple[str, str]:
    """Split review markdown into (corrected_code_or_empty, rest)."""
    match = re.search(r"##\s*Corrected code\s*\n+```(?:python)?\s*\n(.*?)```",
                      review_md, re.DOTALL | re.IGNORECASE)
    if not match:
        return "", review_md
    code = match.group(1).strip()
    rest = (review_md[:match.start()] + review_md[match.end():]).strip()
    return code, rest


if not st.session_state.get("logged_in") or not st.session_state.get("user"):
    st.warning("🔒 Please sign in to use the AI Code Reviewer.")
    if st.button("Proceed to Sign In"):
        st.session_state["logged_in"] = False
        st.rerun()
    st.stop()

st.markdown("""
<div class="hero-container" style="padding: 24px;">
    <div style="display: flex; align-items: center; gap: 14px;">
        <span style="font-size: 38px;">🧑‍💻</span>
        <div>
            <h2 style="margin: 0; color: #0f172a; font-weight: 800;">AI Code Reviewer</h2>
            <p style="color: #475569; font-size: 0.95rem; margin: 4px 0 0 0;">
                Paste Python code for a static review: syntax, logic and
                quality feedback with suggested fixes. Your code is sent to
                the AI provider as text and is <b>never executed</b>.
            </p>
        </div>
    </div>
</div>
""", unsafe_allow_html=True)

code = st.text_area(
    "Python code to review",
    height=260,
    key="cr_code",
    placeholder="Paste your Python code here...",
)

if st.button("Review code", type="primary", key="cr_review"):
    stripped = (code or "").strip()
    if not stripped:
        st.warning("Paste some Python code first.")
    elif len(stripped) > MAX_CODE_CHARS:
        st.error(f"Code is too long ({len(stripped)} chars). Limit is {MAX_CODE_CHARS} — review a smaller piece.")
    else:
        # 1. Local AST syntax check — no execution, no network.
        syntax_problems = _ast_check(stripped)
        if syntax_problems:
            st.error("**Syntax check failed (local, no AI call needed):**")
            for p in syntax_problems:
                st.markdown(f"- `{html.escape(p)}`")
            st.info("Fix the syntax error above, then run the review again for logic and style feedback.")
        else:
            st.success("Local syntax check passed — sending to AI for deeper review...")
            api_key = get_config_value("LEARNAI_GEMINI_API_KEY")
            if not api_key:
                st.info("AI provider is not configured — only the local syntax check is available.")
            else:
                with st.spinner("Reviewing with Gemini..."):
                    review, err = call_gemini(
                        api_key=api_key,
                        system_prompt=REVIEW_SYSTEM,
                        contents=[{"role": "user", "parts": [{"text":
                            "Review this Python code:\n\n```python\n" + stripped + "\n```"}]}],
                    )
                if err or not review:
                    st.warning(
                        "AI review unavailable ("
                        + {"quota": "quota reached", "network": "network error",
                           "configuration": "not configured"}.get(err or "", "provider error")
                        + "). The local syntax check above still applies."
                    )
                else:
                    st.session_state["cr_last_review"] = {
                        "code_len": len(stripped),
                        "syntax_ok": True,
                        "review": review,
                    }
                    st.rerun()

last = st.session_state.get("cr_last_review")
if last:
    st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
    st.markdown("### 📝 AI Review")
    st.caption(
        "AI-generated suggestions only — review them critically; they are "
        "not guaranteed correct solutions. Your code was analyzed statically "
        "and never executed."
    )
    corrected, rest = _extract_corrected(last["review"])
    if corrected and corrected.lower() != "no changes needed":
        st.markdown("**Suggested corrected code** (copy and test it yourself):")
        st.code(corrected, language="python")
    st.markdown(rest)
    if st.button("Clear review", key="cr_clear"):
        st.session_state.pop("cr_last_review", None)
        st.rerun()
