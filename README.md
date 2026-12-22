# To-Do Agent: ReAct and Reflection Engine

A to-do assistant you talk to in plain English. The control loop, tool execution and error recovery are written from scratch in Python, with no agent framework. The packages are `psycopg`, the PostgreSQL driver, and `streamlit`, which only draws the online page.

## Setup (Windows PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

If there is no `.env` yet, copy `.env.example` to `.env`. Then fill in:

- `DATABASE_URL`: your Neon connection string
- `OPENROUTER_API_KEY`: from https://openrouter.ai/keys

`LLM_MODEL` and `HOLIDAY_COUNTRY` already have defaults. If a free model is overloaded (HTTP 429), set `LLM_MODEL` to another one, such as `nvidia/nemotron-3.5-lightning:free`. The `tasks` table is created on the first run.

## Run

```powershell
python main.py                        # web page at http://127.0.0.1:8000
python main.py --terminal             # chat in the terminal
python main.py "what is due Friday?"  # one request in the terminal
.venv\Scripts\python -m unittest -v   # tests: no network or database needed
```

`main.py` switches to the project's `.venv` by itself.

To try the Streamlit page on your computer: `.venv\Scripts\python -m streamlit run streamlit_app.py`

## Deploy to Streamlit Community Cloud

1. Put the project in a GitHub repository. `.gitignore` keeps `.env` and `.venv` out; check that `.env` is not there before you push.
2. At https://share.streamlit.io, create an app from that repository with `streamlit_app.py` as the main file.
3. In the advanced settings, paste these secrets with your own values. The quotes are needed.

   ```toml
   DATABASE_URL = "your Neon connection string"
   OPENROUTER_API_KEY = "your OpenRouter key"
   LLM_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
   HOLIDAY_COUNTRY = "US"
   APP_PASSWORD = "a password you choose"
   TIMEZONE = "your timezone, such as America/New_York"
   ```

Set `APP_PASSWORD`: without it, anyone with the link can change your tasks and use up your requests. Everyone who signs in shares the same task list. Set `TIMEZONE` too, or "today" may be a day off.

Each request is separate: the agent remembers tasks, but not earlier messages. When it asks which task you mean, repeat the request with the task's id.

Free OpenRouter models allow 20 requests a minute and 50 a day (1,000 a day once you have bought 10 credits). Each step of the agent uses at least one request.

## How it works

1. **Think:** the model replies with `Thought`, `Action` and `Action Input`, or a `Final Answer`.
2. **Act:** the arguments are checked and the tool runs. It returns `ok`, `output` and `error_type`, and never raises.
3. **Observe:** the result is added to the next prompt, and the loop repeats.

When a step fails, the error type picks the recovery:

- **Temporary** (timeout, server error, rate limit): retry up to 3 times with growing delays. No reflection.
- **Bad format, tool name or arguments:** prompt again with the reply format or the tool's argument schema.
- **Anything else** (no match, several matches, past date, repeated action): the model reflects and returns a diagnosis and a lesson. The lesson is added to the next prompt, so the next attempt is different.

A request ends with a report of what was tried after 12 steps, or when an error comes after 3 format errors or 3 reflections are already used up.

## Files

- `agent.py`: prompts, parser, ReAct loop and reflection
- `tools.py`: the 8 tools and the registry
- `llm.py`: OpenRouter client and mock LLM
- `common.py`: result object, `.env` reader and HTTP helper
- `app.py`, `index.html`: web page, using only Python's built-in web server
- `streamlit_app.py`: the page to deploy on Streamlit
- `main.py`: starts the web page or the terminal chat
- `schema.sql`: the `tasks` table
- `test_agent.py`: tests

## Demo ideas

- `add a task to write the report, due Friday, 3 hours`
- `move everything due on Friday to Monday and tell me how many hours I have booked that day`
- `is anything due on a public holiday?`
- Recovery: add "Write report", then ask `mark the essay task as done`. The search fails, the agent reflects, and it tries something different.
