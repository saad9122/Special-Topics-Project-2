"""The task tools. Each one returns a Result and never raises."""
import os
from datetime import date
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from common import Result, fail, fetch_json

# An estimate of 0 means none was given, so it is shown as null.
COLUMNS = "id, title, notes, due_date, NULLIF(estimate_hours, 0) AS estimate_hours, status"


def connect():
    try:
        return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=15, row_factory=dict_row)
    except psycopg.OperationalError as error:
        raise ConnectionError(f"Could not connect to the database: {error}") from error


def query(sql, params=()):
    """Run one statement in its own transaction and return the rows."""
    with connect() as connection:
        return connection.execute(sql, params).fetchall()


def init_db():
    with connect() as connection:
        connection.execute(Path(__file__).with_name("schema.sql").read_text())


# --- task tools ---------------------------------------------------------------

def is_past(day):
    return day is not None and day < date.today()


def one_task(rows, task_id):
    return Result(True, rows[0]) if rows else fail("no_match", f"There is no task with id {task_id}")


def add_task(title, notes="", due_date=None, estimate_hours=0):
    if is_past(due_date):
        return fail("past_date", f"{due_date} is in the past (today is {date.today()})")
    return Result(True, query(
        "INSERT INTO tasks (title, notes, due_date, estimate_hours) "
        f"VALUES (%s, %s, %s, %s) RETURNING {COLUMNS}",
        (title, notes, due_date, estimate_hours))[0])


def update_task(id, **changes):
    if not changes:
        return fail("bad_args", "Give at least one field to change")
    if is_past(changes.get("due_date")):
        return fail("past_date", f"{changes['due_date']} is in the past (today is {date.today()})")
    # Column names are safe here: run_tool only lets through names from the registry.
    assignments = ", ".join(f"{column} = %s" for column in changes)
    return one_task(query(f"UPDATE tasks SET {assignments} WHERE id = %s RETURNING {COLUMNS}",
                          (*changes.values(), id)), id)


def complete_task(id):
    return update_task(id, status="done")


def delete_task(id):
    return one_task(query(f"DELETE FROM tasks WHERE id = %s RETURNING {COLUMNS}", (id,)), id)


def list_tasks(due_date=None, status=None):
    return Result(True, query(
        f"SELECT {COLUMNS} FROM tasks "
        "WHERE (%s::date IS NULL OR due_date = %s) AND (%s::text IS NULL OR status = %s) "
        "ORDER BY due_date NULLS LAST, id",
        (due_date, due_date, status, status)))


def find_task(title):
    words = title.split()
    conditions = " AND ".join(["strpos(lower(title), lower(%s::text)) > 0"] * len(words))
    rows = query(f"SELECT {COLUMNS} FROM tasks WHERE {conditions} ORDER BY id", words)
    exact = [row for row in rows if row["title"].lower() == title.lower()]
    if len(exact) == 1:
        rows = exact
    if not rows:
        return fail("no_match", f"No task title contains all the words in '{title}'")
    if len(rows) > 1:
        matches = "; ".join(f"id {r['id']}: {r['title']} (due {r['due_date']}, {r['status']})" for r in rows)
        return fail("ambiguous", f"{len(rows)} tasks match '{title}': {matches}")
    return Result(True, rows[0])


def day_summary(date):
    return Result(True, query(
        "SELECT count(*) AS task_count, coalesce(sum(estimate_hours), 0) AS total_hours, "
        "coalesce(sum(estimate_hours) FILTER (WHERE status = 'open'), 0) AS hours_still_open, "
        "count(*) FILTER (WHERE estimate_hours = 0) AS tasks_without_estimate "
        "FROM tasks WHERE due_date = %s", (date,))[0])


def check_holiday(date):
    country = (os.environ.get("HOLIDAY_COUNTRY") or "US").upper()
    result = fetch_json(f"https://date.nager.at/api/v3/PublicHolidays/{date.year}/{country}", timeout=15)
    if not result.ok:
        return result
    names = [h["name"] for h in result.output if h["date"] == date.isoformat()]
    return Result(True, {"date": date, "country": country, "is_holiday": bool(names), "holidays": names})


# --- registry -----------------------------------------------------------------
# args: name -> type. A trailing "?" marks an optional argument.
# writes: the tool changes data.

def tool(function, description, writes=False, **args):
    return {"function": function, "description": description, "writes": writes, "args": args}


TOOLS = {
    "add_task": tool(add_task, "Create a task.", True,
                     title="text", notes="text?", due_date="date?", estimate_hours="number?"),
    "update_task": tool(update_task, "Change fields of one task. Send only the fields to change.", True,
                        id="integer", title="text?", notes="text?", due_date="date?",
                        estimate_hours="number?", status="status?"),
    "complete_task": tool(complete_task, "Mark one task as done.", True, id="integer"),
    "delete_task": tool(delete_task, "Delete one task permanently.", True, id="integer"),
    "list_tasks": tool(list_tasks, "List tasks, optionally only one due date or status.",
                       due_date="date?", status="status?"),
    "find_task": tool(find_task, "Find one task by words in its title.", title="text"),
    "day_summary": tool(day_summary, "Task count and total estimated hours for one day.", date="date"),
    "check_holiday": tool(check_holiday, "Check whether a day is a public holiday.", date="date"),
}

HINTS = {"date": '"YYYY-MM-DD"', "status": '"open" or "done"', "text": "text",
         "number": "number", "integer": "integer"}


def describe(name, tools=TOOLS):
    """One line with the tool's argument schema, used in prompts and reminders."""
    args = ", ".join(f"{arg}: {HINTS[kind.rstrip('?')]}{' (optional)' if kind.endswith('?') else ''}"
                     for arg, kind in tools[name]["args"].items())
    return f"{name}({args}) - {tools[name]['description']}"


def convert(kind, value):
    """Check one argument and return it as a Python value, or raise ValueError."""
    is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "text" and isinstance(value, str) and value.strip():
        return value.strip()
    if kind == "date" and isinstance(value, str):
        return date.fromisoformat(value)
    if kind == "status" and value in ("open", "done"):
        return value
    if kind == "number" and is_number and 0 <= value <= 1000:
        return value
    if kind == "integer" and is_number and value == int(value):
        return int(value)
    raise ValueError


def run_tool(name, args, tools=TOOLS):
    """Validate the arguments and run the tool. Always returns a Result."""
    if name not in tools:
        return fail("unknown_tool", f"There is no tool called '{name}'. Tools: {', '.join(tools)}")
    schema = tools[name]["args"]
    args = {key: value for key, value in args.items() if value is not None}
    problems = [f"unknown argument '{key}'" for key in args if key not in schema]
    clean = {}
    for key, kind in schema.items():
        if key in args:
            try:
                clean[key] = convert(kind.rstrip("?"), args[key])
            except (ValueError, OverflowError):
                problems.append(f"'{key}' must be {HINTS[kind.rstrip('?')]}, got {args[key]!r}")
        elif not kind.endswith("?"):
            problems.append(f"missing argument '{key}'")
    if problems:
        return fail("bad_args", "; ".join(problems))
    try:
        return tools[name]["function"](**clean)
    except ConnectionError as error:
        # Nothing ran yet, so a retry is safe. If the connection drops halfway instead,
        # the change may have been saved, so that counts as "failed" and is not retried.
        return fail("temporary", str(error))
    except Exception as error:
        return fail("failed", f"{type(error).__name__}: {error}")
