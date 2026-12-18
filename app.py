"""Local-only Streamlit interface for the Conversation Archive (distributable)."""
from __future__ import annotations

import html
import json
import re

import pandas as pd
import plotly.express as px
import streamlit as st

from config import DB_PATH, load_config
from archive_core import (
    archive_stats, connect, get_lm_client, get_model_id, hybrid_retrieve,
    llm_base_url, lm_error, lm_online, monthly_activity, participant_options, person_stats,
    search_messages, set_thread_excluded, thread_label_rows, thread_message_count,
    thread_messages, yearly_language_stats,
)

CONFIG = load_config()
OWNER = CONFIG.get("owner_display_name") or "you"

st.set_page_config(page_title="Data-Dex", page_icon="🧠",
                   layout="wide", initial_sidebar_state="expanded")

st.markdown("""
<style>
.stApp {background:linear-gradient(135deg,#0d1020,#171b32);}
[data-testid="stSidebar"] {background:#10152a;}
.evidence {border-left:3px solid #6f7cff;padding:.6rem .9rem;margin:.5rem 0;background:#151a31;}
.small {color:#9ca5ca;font-size:.83rem}.quote {color:#eef0ff}
</style>
""", unsafe_allow_html=True)

SYSTEM_PROMPT = f"""You are a local, private, evidence-based conversation analyst assisting {OWNER}.
Use only the supplied archive evidence. Distinguish observation from hypothesis.
Cite message IDs in square brackets for factual claims. Include counterexamples and
uncertainty. Never diagnose {OWNER} or state another person's hidden motives as fact.
You may identify communication patterns and offer reflective, non-leading questions.
Do not claim access to a subconscious; frame interpretations as testable hypotheses."""


def stream_answer(messages):
    client = get_lm_client()
    stream = client.chat.completions.create(
        model=get_model_id(client), messages=messages, temperature=0.35, stream=True)
    for chunk in stream:
        yield chunk.choices[0].delta.content or ""


def source_block(item):
    dates = f'{item.get("start_at") or "?"} to {item.get("end_at") or "?"}'
    st.markdown(f'<div class="evidence"><b>{html.escape(item["title"])}</b><br><span class="small">'
                f'{item["platform"]} · {dates} · relevance {item["score"]:.3f}</span><br>'
                f'<span class="quote">{html.escape(item["text"][:1400])}</span></div>',
                unsafe_allow_html=True)


def build_evidence_map(topic, person_id=None, start_date=None, end_date=None):
    from pyvis.network import Network
    retrieved = hybrid_retrieve(topic, person_id, start_date, end_date, 18)
    context = "\n\n".join(item["text"] for item in retrieved)[:18000]
    prompt = f"""Create an evidence graph about: {topic}
Return JSON only: {{"nodes":[{{"id":"n1","label":"...","type":"person|event|topic|pattern","evidence_ids":[1]}}],
"edges":[{{"from":"n1","to":"n2","label":"..."}}]}}.
Every pattern/event must cite message IDs present in evidence. Prefer observations,
counterexamples, and time links; do not diagnose or assert hidden motives.\nEVIDENCE:\n{context}"""
    client = get_lm_client()
    response = client.chat.completions.create(
        model=get_model_id(client), messages=[{"role":"user","content":prompt}],
        temperature=0.2).choices[0].message.content
    match = re.search(r"\{.*\}", response, re.S)
    if not match:
        raise ValueError("The model did not return a JSON graph. Try a simpler topic.")
    data = json.loads(match.group())
    net = Network(height="680px", width="100%", bgcolor="#0d1020",
                  font_color="#eef0ff", cdn_resources="in_line")
    colors = {"person":"#4d96ff","event":"#ff9f1c","topic":"#6bcb77","pattern":"#c77dff"}
    for node in data.get("nodes", []):
        evidence = ", ".join(str(x) for x in node.get("evidence_ids", []))
        net.add_node(node["id"], label=node["label"],
                     color=colors.get(node.get("type"), "#888899"),
                     title=f'Evidence message IDs: {evidence}')
    for edge in data.get("edges", []):
        if edge.get("from") and edge.get("to"):
            net.add_edge(edge["from"], edge["to"], label=edge.get("label", ""))
    return net.generate_html(), retrieved


with st.sidebar:
    st.title("🧠 Data-Dex")
    st.caption("Your Data Index. Taking your data back from the man, to make it work for YOU... man.")
    page = st.radio("Navigate",
        ["💬 Evidence Chat", "🔎 Messages", "👥 People", "🧹 Spam Review",
         "🕸️ Evidence Map", "🪞 Reflection Lab", "📈 Timeline"])
    st.divider()
    online = lm_online()
    st.success("Local model: online") if online else st.error(
        f"Local model offline at {llm_base_url()} ({lm_error()}). Start LM Studio's local server and load a model.")
    st.caption("100% local · Facebook + Instagram · evidence-linked")

stats = archive_stats() if DB_PATH.exists() else None
if not stats:
    st.error("Archive not built yet. Close this page and run run.bat to set up.")
    st.stop()

people = participant_options()
people_labels = {f'{row["display_name"]} · {row["platform"]} ({row["message_count"]:,})': row["id"] for row in people}


if page == "💬 Evidence Chat":
    st.title("💬 Evidence Chat")
    st.caption("Answers are assembled from local conversation windows and cite exact message IDs.")
    c1, c2, c3 = st.columns([2,1,1])
    with c1: selected_person = st.selectbox("Focus person (optional)", ["All"] + list(people_labels))
    with c2: start = st.date_input("From", value=None)
    with c3: end = st.date_input("To", value=None)
    person_id = people_labels.get(selected_person)
    if "chat" not in st.session_state:
        st.session_state.chat = []
    for msg in st.session_state.chat:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
    if prompt := st.chat_input("Ask about a conversation, event, relationship, idea, or pattern..."):
        st.session_state.chat.append({"role":"user","content":prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        if not online:
            st.error("Start your local model server first (LM Studio or Ollama).")
        else:
            with st.spinner("Retrieving exact and semantic evidence..."):
                sources = hybrid_retrieve(prompt, person_id, start, end, 14)
            evidence = "\n\n---\n\n".join(item["text"] for item in sources)[:30000]
            request = f"QUESTION: {prompt}\n\nARCHIVE EVIDENCE:\n{evidence}"
            history = st.session_state.chat[-9:-1]
            messages = [{"role":"system","content":SYSTEM_PROMPT}] + history + [{"role":"user","content":request}]
            with st.chat_message("assistant"):
                answer = st.write_stream(stream_answer(messages))
            st.session_state.chat.append({"role":"assistant","content":answer})
            with st.expander(f"Evidence windows ({len(sources)})"):
                for source in sources:
                    source_block(source)

elif page == "🔎 Messages":
    st.title("🔎 Exact Message Explorer")
    st.caption("Browse complete content directly from your local database; AI is not required.")
    c1, c2, c3, c4 = st.columns([2,2,1,1])
    with c1: query = st.text_input("Exact/full-text search")
    with c2: selected = st.selectbox("Person", ["All"] + list(people_labels), key="msg_person")
    with c3: platform = st.selectbox("Platform", ["All","facebook","instagram"])
    with c4: limit = st.number_input("Results", 25, 1000, 200)
    include_spam = st.checkbox("Include rooms marked as spam/excluded", value=False)
    rows = search_messages(query, people_labels.get(selected), None if platform=="All" else platform,
                           None, None, int(limit), include_spam=include_spam)
    st.write(f"{len(rows):,} matching messages")
    for row in rows:
        with st.expander(f'[{row["id"]}] {row["sender"]} · {row["sent_at"] or row["timestamp_raw"]} · {row["title"]}'):
            st.write(row["body"] or f'[{row["event_type"]}]')
            if st.button("Open complete thread", key=f'thread_{row["id"]}'):
                st.session_state.open_thread = row["thread_id"]
    if st.session_state.get("open_thread"):
        thread_id = st.session_state.open_thread
        total_msgs = thread_message_count(thread_id)
        page_size = 500
        total_pages = max(1, (total_msgs + page_size - 1) // page_size)
        thread_page = st.number_input("Thread page", 1, total_pages, 1, key=f"tp_{thread_id}")
        st.divider(); st.subheader(f"Complete thread · {total_msgs:,} records · page {thread_page}/{total_pages}")
        for row in thread_messages(thread_id, page_size, (thread_page-1)*page_size):
            st.markdown(f'**[{row["id"]}] {row["sender"]}** · {row["sent_at"] or row["timestamp_raw"]}')
            st.write(row["body"] or f'[{row["event_type"]}]')


elif page == "👥 People":
    st.title("👥 Relationship Statistics")
    frame = pd.DataFrame([dict(row) for row in person_stats(250)])
    st.caption("Counts come from parsed message records, deduplicated across overlapping exports.")
    st.dataframe(frame, width="stretch", hide_index=True)
    if not frame.empty:
        fig = px.bar(frame.head(30), x="message_count", y="display_name", color="platform",
                     orientation="h", template="plotly_dark", title="Top contacts by exchanged messages")
        fig.update_layout(yaxis={"categoryorder":"total ascending"}, paper_bgcolor="rgba(0,0,0,0)")
        st.plotly_chart(fig, width="stretch")

elif page == "🧹 Spam Review":
    st.title("🧹 Spam and Group-Room Review")
    st.caption("Nothing is deleted. Excluded rooms stay searchable when you enable the spam toggle.")
    label_frame = pd.DataFrame([dict(row) for row in thread_label_rows()])
    c1, c2 = st.columns(2)
    with c1: only_flagged = st.checkbox("Show only excluded/likely spam", value=True)
    with c2: only_groups = st.checkbox("Show only group chats", value=False)
    shown = label_frame.copy()
    if only_flagged: shown = shown[shown["excluded"] == 1]
    if only_groups: shown = shown[shown["thread_type"] == "group"]
    st.dataframe(shown[["id","title","platform","area","thread_type","messages",
                        "participants","owner_messages","excluded","reason"]],
                 width="stretch", hide_index=True, height=420)
    options = {f'{row["title"]} · {row["messages"]:,} messages · ID {row["id"]}': row
               for row in thread_label_rows()}
    if options:
        choice = st.selectbox("Review a thread", list(options))
        selected_row = options[choice]
        exclude_value = st.checkbox("Exclude this thread from AI analysis and statistics",
                                    value=bool(selected_row["excluded"]), key=f'ex_{selected_row["id"]}')
        if st.button("Save classification"):
            set_thread_excluded(selected_row["id"], exclude_value)
            st.success("Saved. Restart run.bat to refresh the semantic index.")
            st.rerun()

elif page == "🕸️ Evidence Map":
    st.title("🕸️ Temporal Evidence Map")
    st.caption("The model proposes links, but every analytical node points back to message IDs.")
    topic = st.text_input("Event, idea, relationship, or recurring pattern")
    selected = st.selectbox("Focus person (optional)", ["All"] + list(people_labels), key="map_person")
    c1, c2 = st.columns(2)
    with c1: start = st.date_input("Map from", value=None, key="map_start")
    with c2: end = st.date_input("Map to", value=None, key="map_end")
    if st.button("Build evidence map", type="primary", disabled=not online) and topic:
        with st.spinner("Linking people, events, topics, counterexamples, and exact evidence..."):
            map_html, sources = build_evidence_map(topic, people_labels.get(selected), start, end)
        st.components.v1.html(map_html, height=700)
        with st.expander("Evidence used"):
            for source in sources: source_block(source)


elif page == "🪞 Reflection Lab":
    st.title("🪞 Evidence-Based Reflection Lab")
    st.caption("Explores testable hypotheses—not diagnoses. Question purposes are disclosed.")
    topic = st.text_area("What should the archive examine?",
                         placeholder="How did my approach to conflict change over time?")
    selected = st.selectbox("Focus person (optional)", ["All"] + list(people_labels), key="ref_person")
    if st.button("Generate reflection", type="primary", disabled=not online) and topic:
        with st.spinner("Looking for patterns and counterevidence..."):
            sources = hybrid_retrieve(topic, people_labels.get(selected), None, None, 18)
            evidence = "\n\n---\n\n".join(item["text"] for item in sources)[:36000]
            prompt = f"""REFLECTION TOPIC: {topic}\n\nEVIDENCE:\n{evidence}\n\nProduce:
1. Observations with message-ID citations and dates.
2. Two or three testable hypotheses, each with confidence and alternative explanations.
3. Counterevidence or missing evidence.
4. Changes over time.
5. Six open-ended, non-leading reflection questions. Explain what each explores;
do not disguise them as a covert psychological test.
6. Practical growth experiments that do not assume any diagnosis."""
            response = get_lm_client().chat.completions.create(
                model=get_model_id(get_lm_client()),
                messages=[{"role":"system","content":SYSTEM_PROMPT},{"role":"user","content":prompt}],
                temperature=0.35).choices[0].message.content
            st.session_state.reflection_analysis = response
            st.session_state.reflection_topic = topic
        st.markdown(response)
    if st.session_state.get("reflection_analysis"):
        journal = st.text_area("Your private response / journal entry", height=220)
        if st.button("Save reflection locally") and journal:
            with connect() as conn:
                conn.execute("INSERT INTO reflections(created_at,topic,response,analysis) VALUES(datetime('now'),?,?,?)",
                             (st.session_state.reflection_topic, journal, st.session_state.reflection_analysis))
                conn.commit()
            st.success("Saved only inside your local conversation_archive.db")

elif page == "📈 Timeline":
    st.title("📈 Longitudinal Patterns")
    st.caption("Descriptive statistics only. Check apparent changes against context and sample size.")
    activity = pd.DataFrame([dict(row) for row in monthly_activity()])
    language = pd.DataFrame([dict(row) for row in yearly_language_stats()])
    if not activity.empty:
        fig = px.line(activity, x="month", y="messages", color="platform",
                      template="plotly_dark", title="Messages over time")
        fig.update_layout(paper_bgcolor="rgba(0,0,0,0)")
        st.plotly_chart(fig, width="stretch")
    if not language.empty:
        st.subheader("Your message-level language indicators by year")
        st.dataframe(language, width="stretch", hide_index=True)
        metric = st.selectbox("Chart indicator", ["avg_chars","questions_per_message",
                                                   "apology_messages","gratitude_messages"])
        fig2 = px.bar(language, x="year", y=metric, template="plotly_dark")
        fig2.update_layout(paper_bgcolor="rgba(0,0,0,0)")
        st.plotly_chart(fig2, width="stretch")

with st.sidebar:
    st.divider()
    st.metric("Messages", f'{stats["messages"]:,}')
    st.metric("Threads", f'{stats["threads"]:,}')
    st.metric("People", f'{stats["people"]:,}')
    st.caption(f'{stats["first_date"] or "?"} → {stats["last_date"] or "?"}')
