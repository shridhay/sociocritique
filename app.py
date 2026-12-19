import streamlit as st
from google import genai
from pathlib import Path
import tempfile
import os
import re

def check_password():
    if "authenticated" not in st.session_state:
        st.session_state.authenticated = False

    if not st.session_state.authenticated:
        st.title("Login")
        password = st.text_input("Enter password", type="password")
        if st.button("Login"):
            if password == st.secrets["APP_PASSWORD"]:
                st.session_state.authenticated = True
                st.rerun()
            else:
                st.error("Incorrect password")
        st.stop()

check_password()

st.title("HRI Study Critique")
st.write(
    "Upload a target study design as a PDF or paste as plaintext. "
    "Gemini will critique it against a set of reference HRI papers. "
    "Get a Gemini API key at [Google AI Studio](https://aistudio.google.com/app/apikey)."
)

REFERENCE_PAPERS_PATH = Path.home() / "Downloads" / "hricritiq-main" / "core"

GOOGLE_API_KEY = st.text_input("Google Gemini API Key", type="password")
if not GOOGLE_API_KEY:
    st.info("Please provide your Google Gemini API key to continue...", icon="🗝️")
else:
    client = genai.Client(api_key=GOOGLE_API_KEY)

    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "src_files" not in st.session_state:
        st.session_state.src_files = []
    if "src_names" not in st.session_state:
        st.session_state.src_names = []
    if "excluded_refs" not in st.session_state:
        st.session_state.excluded_refs = set()
    if "dst_files" not in st.session_state:
        st.session_state.dst_files = []
    if "dst_text" not in st.session_state:
        st.session_state.dst_text = None
    if "critique_generated" not in st.session_state:
        st.session_state.critique_generated = False
    if "critique_points" not in st.session_state:
        st.session_state.critique_points = []
    if "novelty_checks" not in st.session_state:
        st.session_state.novelty_checks = {}
    if "submitted" not in st.session_state:
        st.session_state.submitted = False
    if "exclusion_reasons" not in st.session_state:
        st.session_state.exclusion_reasons = {}
    if "novelty_reasons" not in st.session_state:
        st.session_state.novelty_reasons = {}

    # --- Hardcoded reference papers ---
    if not st.session_state.src_files:
        pdf_files = list(REFERENCE_PAPERS_PATH.glob("*.pdf"))
        if pdf_files:
            with st.spinner(f"Loading {len(pdf_files)} reference papers..."):
                for pdf_path in pdf_files:
                    gemini_file = client.files.upload(
                        file=str(pdf_path),
                        config=dict(mime_type="application/pdf")
                    )
                    st.session_state.src_files.append(gemini_file)
                    st.session_state.src_names.append(pdf_path.name)
            st.success(f"✓ Loaded {len(pdf_files)} reference papers from `{REFERENCE_PAPERS_PATH}`")
        else:
            st.warning(f"No PDFs found in `{REFERENCE_PAPERS_PATH}`. Continuing without reference papers.")

    # --- Reference paper selection ---
    if st.session_state.src_files:
        st.subheader("Reference Papers")
        st.write("Uncheck any papers you want to exclude from the critique:")

        for i, name in enumerate(st.session_state.src_names):
            included = st.checkbox(
                name,
                value=i not in st.session_state.excluded_refs,
                key=f"ref_{i}"
            )
            if not included:
                st.session_state.excluded_refs.add(i)
            else:
                st.session_state.excluded_refs.discard(i)

        active_count = len(st.session_state.src_files) - len(st.session_state.excluded_refs)
        st.caption(f"{active_count} of {len(st.session_state.src_files)} reference papers active.")

    # --- Target study ---
    st.subheader("Target Study Design")
    input_mode = st.radio("How would you like to provide the target study?", ["Upload PDF", "Paste Text"], horizontal=True)

    if input_mode == "Upload PDF":
        st.session_state.dst_text = None
        target_upload = st.file_uploader("Upload target study design (PDF)", type="pdf", key="target")

        if target_upload is not None and not st.session_state.dst_files:
            with st.spinner("Uploading target study to Gemini..."):
                with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
                    tmp.write(target_upload.read())
                    tmp_path = tmp.name
                gemini_file = client.files.upload(
                    file=tmp_path,
                    config=dict(mime_type="application/pdf")
                )
                os.unlink(tmp_path)
                st.session_state.dst_files = [gemini_file]
            st.success(f"'{target_upload.name}' uploaded. Generating critique...")
            st.session_state.critique_generated = False
            st.session_state.critique_points = []
            st.session_state.novelty_checks = {}
            st.session_state.submitted = False
            st.session_state.exclusion_reasons = {}
            st.session_state.novelty_reasons = {}

        if target_upload is None and st.session_state.dst_files:
            st.session_state.dst_files = []
            st.session_state.messages = []
            st.session_state.critique_generated = False
            st.session_state.critique_points = []
            st.session_state.novelty_checks = {}
            st.session_state.submitted = False
            st.session_state.exclusion_reasons = {}
            st.session_state.novelty_reasons = {}

    else:  # Paste Text
        st.session_state.dst_files = []
        pasted_text = st.text_area("Paste the target study text here", height=200)

        if pasted_text and pasted_text != st.session_state.dst_text:
            st.session_state.dst_text = pasted_text
            st.session_state.messages = []
            st.session_state.critique_generated = False
            st.session_state.critique_points = []
            st.session_state.novelty_checks = {}
            st.session_state.submitted = False
            st.session_state.exclusion_reasons = {}
            st.session_state.novelty_reasons = {}
        elif not pasted_text:
            st.session_state.dst_text = None
            st.session_state.critique_generated = False

        if st.session_state.dst_text:
            st.success(f"Text loaded ({len(st.session_state.dst_text)} characters).")

    # --- Auto-generate critique on first upload ---
    has_target = st.session_state.dst_files or st.session_state.dst_text
    if has_target and not st.session_state.critique_generated:
        prompt1 = "Given the following reference HRI papers: "
        prompt2 = ". Generate an in-depth critique of this study design: "
        prompt3 = (
            ". Please make sure to highlight where tenets of good experimental study design are violated. "
            "Format your response as a numbered list where each item is a single distinct critique point. "
            "Each point should start with a number and period, e.g. '1. ', '2. ', etc."
        )

        active_src_files = [
            f for i, f in enumerate(st.session_state.src_files)
            if i not in st.session_state.excluded_refs
        ]

        if active_src_files:
            contents = [prompt1, *active_src_files, prompt2]
        else:
            contents = [prompt2]

        if st.session_state.dst_files:
            contents += [*st.session_state.dst_files, prompt3]
        else:
            contents += [st.session_state.dst_text, prompt3]

        with st.spinner("Generating initial critique..."):
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=contents
            )

        raw = response.text
        points = re.split(r'\n(?=\d+\.)', raw.strip())
        st.session_state.critique_points = [p.strip() for p in points if p.strip()]
        st.session_state.novelty_checks = {i: False for i in range(len(st.session_state.critique_points))}
        st.session_state.messages.append({"role": "assistant", "content": raw})
        st.session_state.critique_generated = True

    # --- Display critique with novelty checkboxes ---
    if st.session_state.critique_points and not st.session_state.submitted:
        st.divider()
        st.subheader("Initial Critique")
        st.write("Check any points you consider **novel** contributions or findings:")

        for i, point in enumerate(st.session_state.critique_points):
            col1, col2 = st.columns([0.05, 0.95])
            with col1:
                st.session_state.novelty_checks[i] = st.checkbox(
                    "",
                    value=st.session_state.novelty_checks.get(i, False),
                    key=f"novelty_{i}"
                )
            with col2:
                if st.session_state.novelty_checks.get(i):
                    st.success(point)
                else:
                    st.markdown(point)

        checked = [st.session_state.critique_points[i] for i, v in st.session_state.novelty_checks.items() if v]
        if checked:
            st.info(f"✓ You have marked {len(checked)} of {len(st.session_state.critique_points)} points as novel.")

        st.divider()
        if st.button("Submit", type="primary"):
            st.session_state.submitted = True
            st.rerun()

    # --- Post-submit explanation prompts ---
    elif st.session_state.submitted:
        st.divider()
        st.subheader("Review Submitted")

        has_exclusions = len(st.session_state.excluded_refs) > 0
        has_novel = any(st.session_state.novelty_checks.values())

        if not has_exclusions and not has_novel:
            st.info("No papers were excluded and no critique points were marked as novel. Nothing to explain!")
        else:
            st.write("Please provide explanations below, then scroll down to continue to the chat.")

            # Exclusion reason prompts
            if has_exclusions:
                st.subheader("Excluded Reference Papers")
                st.write("Why did you exclude the following papers?")
                for i in sorted(st.session_state.excluded_refs):
                    name = st.session_state.src_names[i]
                    st.session_state.exclusion_reasons[i] = st.text_area(
                        f"Reason for excluding `{name}`:",
                        value=st.session_state.exclusion_reasons.get(i, ""),
                        key=f"excl_reason_{i}",
                        height=100
                    )

            # Novelty reason prompts
            if has_novel:
                st.subheader("Novel Critique Points")
                st.write("Why did you mark the following points as novel?")
                for i, is_novel in st.session_state.novelty_checks.items():
                    if is_novel:
                        point = st.session_state.critique_points[i]
                        st.session_state.novelty_reasons[i] = st.text_area(
                            f"Why is this point novel?",
                            value=st.session_state.novelty_reasons.get(i, ""),
                            key=f"novel_reason_{i}",
                            height=100,
                            help=point
                        )
                        st.caption(f"> {point[:200]}{'...' if len(point) > 200 else ''}")

        # --- Display follow-up chat messages ---
        st.divider()
        follow_up_messages = st.session_state.messages[1:] if st.session_state.messages else []
        for message in follow_up_messages:
            with st.chat_message(message["role"]):
                st.markdown(message["content"])

        # --- Chat input for follow-up questions ---
        if prompt := st.chat_input("Ask a follow-up question about the study..."):

            st.session_state.messages.append({"role": "user", "content": prompt})
            with st.chat_message("user"):
                st.markdown(prompt)

            history = [
                genai.types.Content(
                    role="user" if m["role"] == "user" else "model",
                    parts=[genai.types.Part(text=m["content"])]
                )
                for m in st.session_state.messages[:-1]
            ]

            if st.session_state.dst_files:
                current_parts = [
                    genai.types.Part(
                        file_data=genai.types.FileData(file_uri=st.session_state.dst_files[0].uri)
                    ),
                    genai.types.Part(text=prompt)
                ]
            elif st.session_state.dst_text:
                current_parts = [genai.types.Part(text=f"Here is the study text:\n\n{st.session_state.dst_text}\n\n{prompt}")]
            else:
                current_parts = [genai.types.Part(text=prompt)]

            stream = client.models.generate_content_stream(
                model="gemini-2.5-flash",
                contents=history + [
                    genai.types.Content(role="user", parts=current_parts)
                ]
            )

            with st.chat_message("assistant"):
                response = st.write_stream(
                    (chunk.text for chunk in stream if hasattr(chunk, "text") and chunk.text)
                )

            st.session_state.messages.append({"role": "assistant", "content": response})
