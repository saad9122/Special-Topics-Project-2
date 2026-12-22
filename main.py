"""Start here.

python main.py                  open the web page
python main.py --terminal       chat in the terminal
python main.py "your request"   run one request in the terminal
"""
import subprocess
import sys
from pathlib import Path

# Plain `python` may not have the packages, so switch to the project's .venv if there is one.
VENV = Path(__file__).resolve().with_name(".venv")
VENV_PYTHON = VENV / "Scripts" / "python.exe"
if __name__ == "__main__" and VENV_PYTHON.exists() and Path(sys.prefix).resolve() != VENV:
    try:
        sys.exit(subprocess.run([VENV_PYTHON, __file__, *sys.argv[1:]]).returncode)
    except KeyboardInterrupt:
        sys.exit()

import os

import psycopg

import app
from agent import Agent
from common import load_env
from llm import OpenRouterLLM
from tools import init_db


def setup():
    """Load .env, check it is filled in and prepare the database. Exits with a message if not."""
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    load_env()
    missing = [key for key in ("DATABASE_URL", "OPENROUTER_API_KEY") if not os.environ.get(key)]
    if missing:
        sys.exit(f"Please fill in {' and '.join(missing)} in the .env file, then run this again.")
    try:
        init_db()
    except (ConnectionError, psycopg.Error) as error:
        sys.exit(f"Could not set up the database. Check DATABASE_URL in .env.\n{error}")


def terminal_chat():
    print("To-do agent. Type a request, or 'exit' to quit.")
    while True:
        try:
            request = input("\nYou: ").strip()
            if request.lower() in ("exit", "quit"):
                return
            if request:
                print(f"\nAgent: {Agent(OpenRouterLLM()).run(request)}")
        except (EOFError, KeyboardInterrupt):
            return


if __name__ == "__main__":
    setup()
    if sys.argv[1:] == ["--terminal"]:
        terminal_chat()
    elif len(sys.argv) > 1:
        print(f"\nAgent: {Agent(OpenRouterLLM()).run(' '.join(sys.argv[1:]))}")
    else:
        app.serve()
