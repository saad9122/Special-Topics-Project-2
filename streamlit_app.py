"""The Streamlit page. Run it with `streamlit run streamlit_app.py`, or deploy it."""
import hmac
import os
from itertools import groupby

import streamlit as st

from agent import Agent
from common import load_env, missing_settings
from llm import OpenRouterLLM
from tools import init_db, run_tool

EXAMPLES = ["Add a task to write the report, due Friday, 3 hours",
            "Move everything due on Friday to Monday and tell me how many hours I have booked that day",
            "Is December 25 a public holiday?",
            "Mark the essay task as done"]


def load_settings():
    """Online, settings come from Streamlit's secrets. On your computer, from .env."""
    try:
        for key, value in st.secrets.items():
            os.environ[key] = str(value)
    except FileNotFoundError:
        pass  # no secrets file, which is normal on your own computer
    load_env()


@st.cache_resource(show_spinner=False)
def prepare_database():
    """Runs once per server start, not on every click."""
    init_db()


def check_password():
    """Stop here until the visitor gives APP_PASSWORD. No password is asked if none is set."""
    password = os.environ.get("APP_PASSWORD", "")
    if not password or st.session_state.get("signed_in"):
        return
    with st.form("sign_in"):
        given = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in"):
            if hmac.compare_digest(given.encode(), password.encode()):
                st.session_state.signed_in = True
                st.rerun()
            st.error("That password is not right.")
    st.stop()


def show_log(text):
    """Show one line of the agent's work, with errors and recovery in colour."""
    text = text.strip()
    if text.startswith("Observation: ERROR"):
        st.error(text)
    elif text.startswith(("[retry", "[reflection")):
        st.warning(text)
    else:
        st.code(text, language=None, wrap_lines=True)


def show_answer(text):
    st.markdown(text.replace("$", "\\$"))  # otherwise $...$ is shown as a formula


def show_tasks():
    st.header("Tasks")
    result = run_tool("list_tasks", {})
    if not result.ok:
        st.error(f"Could not load tasks. {result.output}")
    elif not result.output:
        st.caption("No tasks yet. Ask the agent to add one.")
    else:
        for day, tasks in groupby(result.output, key=lambda task: task["due_date"]):
            st.subheader(f"{day:%A, %b %d, %Y}" if day else "No due date")
            for task in tasks:
                hours = f"{task['estimate_hours']:g} h" if task["estimate_hours"] else "no estimate"
                st.text(task["title"])  # st.text, because titles are not trusted as Markdown
                st.caption(f"id {task['id']} · {hours} · {task['status']}")
                if task["notes"]:
                    st.text(task["notes"])


def answer(request):
    """Run the agent, showing each step as it happens, and save the exchange."""
    logs = []

    def log(text):
        logs.append(text)
        show_log(text)

    with st.chat_message("user"):
        st.text(request)
    with st.chat_message("assistant"):
        with st.status("Working…", expanded=True) as status:
            reply = Agent(OpenRouterLLM(), log=log).run(request)
            status.update(label="Steps", state="complete", expanded=False)
        show_answer(reply)
    st.session_state.chat.append((request, logs, reply))


st.set_page_config(page_title="To-Do Agent", page_icon="✅")
load_settings()
st.title("To-Do Agent")
if missing := missing_settings():
    st.error(f"Please set {' and '.join(missing)} in the app's secrets, or in .env on your own computer.")
    st.stop()
check_password()
try:
    prepare_database()
except Exception as error:
    st.error(f"Could not set up the database. Check DATABASE_URL. ({type(error).__name__})")
    st.stop()

chat = st.session_state.setdefault("chat", [])
request = st.chat_input("Type a request")
if not chat and not request:
    examples = st.empty()
    with examples.container():
        st.write("Tell me what to do with your tasks, for example:")
        for example in EXAMPLES:
            if st.button(example, width="stretch"):
                request = example
    if request:
        examples.empty()

for old_request, logs, reply in chat:
    with st.chat_message("user"):
        st.text(old_request)
    with st.chat_message("assistant"):
        with st.expander("Steps"):
            for text in logs:
                show_log(text)
        show_answer(reply)
if request:
    answer(request)

with st.sidebar:  # last, so it shows what the agent just changed
    show_tasks()
