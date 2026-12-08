"""LearnAI Voice Tutor — independent speech + text tutor page.

Separate from views/ai_tutor.py: uses its own session-state keys
("vt_messages"), its own prompts, and never touches chat_history.

Audio flow: st.audio_input -> Gemini generateContent (inline audio/webm)
-> transcript + answer text. Optional "Listen" -> Gemini TTS (WAV) -> st.audio.
"""

import html

import streamlit as st

from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.config import get_config_value
from utils.ai_provider import call_gemini, call_gemini_audio, call_gemini_tts, MAX_AUDIO_BYTES

apply_custom_theme()
render_sidebar_header()

if not st.session_state.get("logged_in") or not st.session_state.get("user"):
    st.warning("🔒 Please sign in to use the Voice Tutor.")
    if st.button("Proceed to Sign In"):
        st.session_state["logged_in"] = False
        st.rerun()
    st.stop()

student = st.session_state["user"]

st.markdown("""
<div class="hero-container" style="padding: 24px;">
    <div style="display: flex; align-items: center; gap: 14px;">
        <span style="font-size: 38px;">🎙️</span>
        <div>
            <h2 style="margin: 0; color: #0f172a; font-weight: 800;">LearnAI Voice Tutor</h2>
            <p style="color: #475569; font-size: 0.95rem; margin: 4px 0 0 0;">
                Ask technical questions out loud, or practice spoken English.
                Text input always works as a fallback.
            </p>
        </div>
    </div>
</div>
""", unsafe_allow_html=True)

st.caption(
    "🔒 Privacy: recorded audio is sent to the Google Gemini API for "
    "transcription and answering, then discarded — LearnAI does not store "
    "recordings. Keep questions under ~20 seconds."
)

MODE_QUESTION = "Ask a technical question"
MODE_ENGLISH = "English communication practice"
mode = st.radio(
    "Mode",
    [MODE_QUESTION, MODE_ENGLISH],
    horizontal=True,
    key="vt_mode",
)

API_KEY = get_config_value("LEARNAI_GEMINI_API_KEY")

if mode == MODE_QUESTION:
    SYSTEM_PROMPT = (
        "You are LearnAI's voice tutor for a university student. "
        "The user may speak or type. First line must be exactly "
        "'TRANSCRIPT: <what the user said>' (for typed input, repeat the "
        "question). Then 'ANSWER:' followed by a clear, concise explanation "
        "suitable for a beginner. Use markdown-lite (bold, short lists). "
        "Never invent facts."
    )
    TEXT_PROMPT = (
        "Transcribe the attached audio and answer the question it contains. "
        "If the audio is unclear, say so in the transcript line."
    )
else:
    SYSTEM_PROMPT = (
        "You are a friendly English conversation coach for a university "
        "student. The user may speak or type in English. First line must be "
        "exactly 'TRANSCRIPT: <what the user said>'. Then reply naturally as "
        "a conversation partner, and end with a 'FEEDBACK:' section listing "
        "up to 3 brief grammar or vocabulary corrections with the corrected "
        "phrase. Keep replies short and encouraging."
    )
    TEXT_PROMPT = (
        "Transcribe the attached audio, respond to it as a conversation "
        "partner, then give brief grammar/vocabulary feedback."
    )

ERROR_MESSAGES = {
    "configuration": "AI provider is not configured. Text answers are unavailable right now.",
    "empty_audio": "No audio was received. Try recording again or type your question.",
    "too_large": "Recording is too long. Please keep it under ~20 seconds or type instead.",
    "quota": "AI quota reached. Please try again later or use text mode.",
    "network": "Network error reaching the AI provider. Check your connection.",
    "malformed": "The AI returned an unreadable response. Please try again.",
    "empty": "The AI returned an empty response. Please try again.",
    "provider": "The AI provider rejected the request. Text mode may still work.",
}


def _split_response(raw: str) -> tuple[str, str]:
    """Split 'TRANSCRIPT: ... ANSWER:/reply ... FEEDBACK:' into parts."""
    transcript, body = "", raw.strip()
    lines = body.splitlines()
    rest = []
    for i, line in enumerate(lines):
        if line.strip().upper().startswith("TRANSCRIPT:"):
            transcript = line.split(":", 1)[1].strip()
            rest = lines[i + 1:]
            break
    else:
        rest = lines
    body = "\n".join(rest).strip()
    # Strip a leading ANSWER: marker if present
    if body.upper().startswith("ANSWER:"):
        body = body.split(":", 1)[1].strip()
    return transcript, body


def _ask_audio(audio_bytes: bytes, mime_type: str) -> tuple[str | None, str | None, str | None]:
    """Return (transcript, answer_text, error)."""
    if not API_KEY:
        return None, None, "configuration"
    if not audio_bytes:
        return None, None, "empty_audio"
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        return None, None, "too_large"
    raw, err = call_gemini_audio(
        api_key=API_KEY,
        system_prompt=SYSTEM_PROMPT,
        audio_bytes=audio_bytes,
        mime_type=mime_type or "audio/webm",
        text_prompt=TEXT_PROMPT,
    )
    if err or not raw:
        return None, None, err or "empty"
    transcript, answer = _split_response(raw)
    return transcript or "(transcript unavailable)", answer or raw, None


def _ask_text(question: str) -> tuple[str | None, str | None, str | None]:
    """Return (transcript, answer_text, error) for typed input."""
    if not API_KEY:
        return None, None, "configuration"
    q = question.strip()
    if not q:
        return None, None, "empty"
    raw, err = call_gemini(
        api_key=API_KEY,
        system_prompt=SYSTEM_PROMPT,
        contents=[{"role": "user", "parts": [{"text": q}]}],
    )
    if err or not raw:
        return None, None, err or "empty"
    transcript, answer = _split_response(raw)
    return transcript or q, answer or raw, None


# --- Conversation state (unique keys, independent of AI Tutor) ---
if "vt_messages" not in st.session_state:
    st.session_state["vt_messages"] = []

# --- Input area: voice first, text fallback always visible ---
col_mic, col_text = st.columns([1, 2])
with col_mic:
    st.markdown("**🎤 Speak**")
    audio = st.audio_input(
        "Record a question (max ~20s)",
        sample_rate=16000,
        key="vt_audio",
    )
with col_text:
    st.markdown("**⌨️ Or type**")
    typed = st.text_input(
        "Type your question or English sentence",
        key="vt_text",
        placeholder="e.g. Explain recursion in Python / I go to college every day",
    )

send_audio = st.button(
    "Send voice message", key="vt_send_audio", disabled=audio is None
)
send_text = st.button("Send", key="vt_send_text", disabled=not (typed or "").strip())

submitted = False
if send_audio and audio is not None:
    audio_bytes = audio.getvalue()
    mime = getattr(audio, "type", None) or "audio/webm"
    with st.status("Processing audio...", expanded=True) as status:
        status.write("⏳ Uploading and processing your recording…")
        if API_KEY:
            status.write("🧠 Generating response from the AI provider…")
        transcript, answer, err = _ask_audio(audio_bytes, mime)
    submitted = True
elif send_text and (typed or "").strip():
    transcript, answer, err = _ask_text(typed)
    submitted = True
else:
    err = None

if submitted:
    if err:
        st.error(ERROR_MESSAGES.get(err, f"Voice tutor error: {err}"))
        st.session_state.pop("vt_audio", None)
    else:
        st.session_state["vt_messages"].append({
            "role": "user",
            "transcript": transcript,
            "content": answer,
            "mode": mode,
        })
        st.session_state["vt_messages"].append({
            "role": "assistant",
            "content": answer,
            "mode": mode,
        })
        st.session_state.pop("vt_text", None)
        st.rerun()

# --- Render conversation ---
st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
for i, msg in enumerate(st.session_state["vt_messages"]):
    with st.chat_message(msg["role"]):
        if msg["role"] == "user" and msg.get("transcript"):
            st.caption(f"🗣️ {html.escape(msg['transcript'])}")
        st.markdown(msg["content"])
        if msg["role"] == "assistant":
            listen_key = f"vt_listen_{i}"
            tts_cache_key = f"vt_tts_{i}"
            if st.button("🔊 Listen", key=listen_key):
                cached = st.session_state.get(tts_cache_key)
                if cached is None:
                    if not API_KEY:
                        st.info("AI provider is not configured; text only.")
                    else:
                        spoken = msg["content"]
                        # Strip markdown-ish noise for cleaner speech
                        spoken = spoken.replace("**", "").replace("`", "")
                        with st.spinner("Generating speech..."):
                            wav, terr = call_gemini_tts(api_key=API_KEY, text=spoken[:3500])
                        if terr or not wav:
                            st.warning(
                                "Spoken reply unavailable ("
                                + ERROR_MESSAGES.get(terr or "empty", "error")
                                + "). The text answer above is still valid."
                            )
                        else:
                            st.session_state[tts_cache_key] = wav
                            st.rerun()
                            cached = wav
                if cached:
                    st.audio(cached, format="audio/wav")

if st.button("🗑️ Clear conversation", key="vt_clear"):
    st.session_state["vt_messages"] = []
    for k in [k for k in st.session_state if k.startswith("vt_tts_")]:
        st.session_state.pop(k, None)
    st.rerun()

st.caption(
    "Voice Tutor is independent of the AI Tutor Assistant — it keeps its own "
    "conversation and is not saved to your chat history."
)
