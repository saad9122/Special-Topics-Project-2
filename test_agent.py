"""Tests for the loop and recovery. They use a mock LLM and fake tools: no network, no database."""
import http.client
import json
import threading
import os
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import psycopg
from streamlit.testing.v1 import AppTest

import app
import tools
from agent import MAX_FORMAT_ERRORS, MAX_REFLECTIONS, MAX_RETRIES, MAX_STEPS, Agent, parse
from common import Result, fail
from llm import MockLLM, OpenRouterLLM
from tools import run_tool, tool


def act(name, args="{}"):
    return f"Thought: next step\nAction: {name}\nAction Input: {args}"


DONE = "Thought: finished\nFinal Answer: All done"
REFLECTION = "Diagnosis: The title is wrong.\nLesson: List all tasks instead."


class Script:
    """A fake tool that returns the given results in order, repeating the last one."""

    def __init__(self, *results):
        self.results, self.calls = list(results), []

    def __call__(self, **args):
        self.calls.append(args)
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]


class ParserTests(unittest.TestCase):
    def test_action(self):
        self.assertEqual(parse(act("find_task", '{"title": "a {b}"}')),
                         ("action", "find_task", {"title": "a {b}"}))

    def test_markdown_and_code_fence(self):
        reply = '**Thought:** x\n**Action:** `find_task`\n**Action Input:**\n```json\n{"title": "a"}\n```'
        self.assertEqual(parse(reply), ("action", "find_task", {"title": "a"}))

    def test_final_answer_keeps_all_lines(self):
        self.assertEqual(parse("Thought: x\nFinal Answer: one\ntwo"), ("final", "one\ntwo"))

    def test_action_before_a_premature_final_answer_wins(self):
        self.assertEqual(parse(act("a") + "\nFinal Answer: done")[0], "action")

    def test_bad_replies(self):
        for reply in ("", "hello", "Action: find_task", act("find_task", "{oops}")):
            self.assertEqual(parse(reply)[0], "error", reply)


class LoopTests(unittest.TestCase):
    def run_agent(self, replies, find, change=None):
        self.llm, self.delays = MockLLM(replies), []
        fake_tools = {"find": tool(find, "Find.", title="text?"),
                      "change": tool(change or Script(Result(True, "changed")), "Change.", True, id="integer")}
        agent = Agent(self.llm, fake_tools, log=lambda _: None, sleep=self.delays.append)
        return agent.run("do something")

    def test_normal_run(self):
        answer = self.run_agent([act("find"), DONE], Script(Result(True, "task 7")))
        self.assertEqual(answer, "All done")
        self.assertIn("task 7", self.llm.prompts[1])

    def test_temporary_error_is_retried_without_the_llm(self):
        find = Script(fail("temporary", "timeout"), fail("temporary", "timeout"), Result(True, "ok"))
        self.assertEqual(self.run_agent([act("find"), DONE], find), "All done")
        self.assertEqual(self.delays, [1, 2])
        self.assertEqual(len(self.llm.prompts), 2)

    def test_lasting_temporary_error_goes_to_reflection(self):
        find = Script(fail("temporary", "timeout"))
        self.assertEqual(self.run_agent([act("find"), REFLECTION, DONE], find), "All done")
        self.assertEqual(len(find.calls), 1 + MAX_RETRIES)

    def test_llm_errors_are_retried_then_reported(self):
        replies = [fail("rate_limit", "slow down"), DONE]
        self.assertEqual(self.run_agent(replies, Script(Result(True))), "All done")
        self.assertEqual(self.delays, [10])
        answer = self.run_agent([fail("failed", "bad key")], Script(Result(True)))
        self.assertIn("bad key", answer)
        self.assertEqual(self.delays, [])

    def test_bad_arguments_reprompt_with_the_schema(self):
        self.run_agent([act("change", '{"id": "x"}'), DONE], Script(Result(True)))
        self.assertIn("Correct usage: change(id: integer)", self.llm.prompts[1])

    def test_bad_format_and_unknown_tool_reprompt_with_the_format(self):
        for reply in ("no action here", act("nonsense")):
            self.run_agent([reply, DONE], Script(Result(True)))
            self.assertIn("Reply in exactly one of these two forms", self.llm.prompts[1])

    def test_lesson_reaches_the_next_prompt(self):
        find = Script(fail("no_match", "nothing found"), Result(True, "found"))
        replies = [act("find", '{"title": "a"}'), REFLECTION, act("find"), DONE]
        self.assertEqual(self.run_agent(replies, find), "All done")
        self.assertNotIn("List all tasks instead.", self.llm.prompts[1])
        self.assertIn("List all tasks instead.", self.llm.prompts[2])
        self.assertEqual(find.calls, [{"title": "a"}, {}])

    def test_repeated_action_is_not_run_again(self):
        find = Script(Result(True, "found"))
        self.run_agent([act("find"), act("find"), REFLECTION, DONE], find)
        self.assertEqual(len(find.calls), 1)
        self.assertIn("repeated_action", self.llm.prompts[2])

    def test_reading_again_after_a_change_is_allowed(self):
        find = Script(Result(True, "found"))
        self.run_agent([act("find"), act("change", '{"id": 1}'), act("find"), DONE], find)
        self.assertEqual(len(find.calls), 2)

    def test_repeating_a_change_is_blocked(self):
        change = Script(Result(True, "changed"))
        self.run_agent([act("change", '{"id": 1}')] * 2 + [REFLECTION, DONE], Script(Result(True)), change)
        self.assertEqual(len(change.calls), 1)

    def test_format_error_limit(self):
        answer = self.run_agent(["bad"] * (MAX_FORMAT_ERRORS + 1), Script(Result(True)))
        self.assertIn("invalid steps", answer)

    def test_reflection_limit_reports_what_was_tried(self):
        replies = []
        for n in range(MAX_REFLECTIONS):
            replies += [act("find", f'{{"title": "t{n}"}}'), REFLECTION]
        answer = self.run_agent(replies + [act("find")], Script(fail("no_match", "nothing found")))
        self.assertIn("ran out of recovery attempts", answer)
        self.assertIn('find {"title": "t0"} -> ERROR (no_match)', answer)

    def test_step_limit(self):
        replies = [act("change", f'{{"id": {n}}}') for n in range(MAX_STEPS)]
        self.assertIn(f"limit of {MAX_STEPS} steps", self.run_agent(replies, Script(Result(True))))


class ToolTests(unittest.TestCase):
    def test_argument_checks(self):
        cases = [("add_task", {}), ("add_task", {"title": " "}), ("day_summary", {"date": "Friday"}),
                 ("add_task", {"title": "a", "estimate_hours": -1}), ("delete_task", {"id": True}),
                 ("list_tasks", {"colour": "red"}), ("update_task", {"id": 1})]
        for name, args in cases:
            self.assertEqual(run_tool(name, args).error_type, "bad_args", (name, args))

    def test_past_date(self):
        yesterday = (date.today() - timedelta(1)).isoformat()
        self.assertEqual(run_tool("add_task", {"title": "a", "due_date": yesterday}).error_type, "past_date")

    def test_a_crashing_tool_becomes_a_result(self):
        def crash():
            raise RuntimeError("boom")
        self.assertEqual(run_tool("x", {}, {"x": tool(crash, "")}).error_type, "failed")

    def test_only_a_failed_connection_is_retried(self):
        with patch.dict("os.environ", DATABASE_URL="x"), patch("psycopg.connect") as connect:
            connect.side_effect = psycopg.OperationalError("no route")
            self.assertEqual(run_tool("list_tasks", {}).error_type, "temporary")
            connect.side_effect = None
            connect.return_value.__exit__.return_value = False
            connect.return_value.__enter__.return_value.execute.side_effect = psycopg.OperationalError("dropped")
            self.assertEqual(run_tool("list_tasks", {}).error_type, "failed")

    def test_holiday(self):
        reply = Result(True, [{"date": "2026-12-25", "name": "Christmas Day"}])
        with patch.object(tools, "fetch_json", return_value=reply):
            self.assertTrue(run_tool("check_holiday", {"date": "2026-12-25"}).output["is_holiday"])
            self.assertFalse(run_tool("check_holiday", {"date": "2026-12-24"}).output["is_holiday"])

    def test_daily_llm_limit_is_not_retried(self):
        reply = fail("rate_limit", "Rate limit exceeded: free-models-per-day")
        with patch("llm.fetch_json", return_value=reply):
            self.assertEqual(OpenRouterLLM().chat("", "").error_type, "failed")


class WebTests(unittest.TestCase):
    def setUp(self):
        self.server = app.Server(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, body, headers or {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, response.read().decode()

    def test_page_and_tasks(self):
        self.assertIn("To-Do Agent", self.request("GET", "/")[1])
        with patch.object(app, "run_tool", return_value=Result(True, [{"id": 1}])):
            self.assertEqual(self.request("GET", "/tasks"), (200, '[{"id": 1}]'))
        with patch.object(app, "run_tool", return_value=fail("temporary", "down")):
            self.assertEqual(self.request("GET", "/tasks")[0], 500)

    def test_chat_streams_steps_then_the_answer(self):
        with patch.object(app, "OpenRouterLLM", return_value=MockLLM([DONE])):
            status, body = self.request("POST", "/chat", '{"message": "hi"}')
        events = [json.loads(line) for line in body.splitlines()]
        self.assertEqual((status, events[0]["type"]), (200, "log"))
        self.assertEqual(events[-1], {"type": "answer", "text": "All done"})

    def test_bad_and_foreign_requests_are_refused(self):
        self.assertEqual(self.request("POST", "/chat", '{"message": " "}')[0], 400)
        self.assertEqual(self.request("POST", "/chat", "[]")[0], 400)
        self.assertEqual(self.request("POST", "/chat", "{}", {"Content-Type": "text/plain"})[0], 403)
        self.assertEqual(self.request("GET", "/tasks", headers={"Host": "evil.example"})[0], 403)


class StreamlitTests(unittest.TestCase):
    def open_page(self, **settings):
        """Run the page with a mock LLM and an empty fake task list."""
        settings = {"DATABASE_URL": "x", "OPENROUTER_API_KEY": "x", "APP_PASSWORD": "", **settings}
        for item in (patch.dict(os.environ, settings), patch("tools.init_db"),
                     patch("tools.query", return_value=[]), patch("common.load_env"),
                     patch("llm.OpenRouterLLM", return_value=MockLLM([act("list_tasks"), DONE]))):
            item.start()
            self.addCleanup(item.stop)
        page = AppTest.from_file(str(Path(__file__).with_name("streamlit_app.py")), default_timeout=20).run()
        self.assertFalse(page.exception)
        return page

    def test_request_shows_steps_and_answer(self):
        page = self.open_page()
        page.chat_input[0].set_value("hi").run()
        self.assertFalse(page.exception)
        self.assertIn("All done", [item.value for item in page.markdown])
        self.assertTrue(any("list_tasks" in item.value for item in page.code))
        page.run()  # the exchange is still there after a rerun
        self.assertIn("All done", [item.value for item in page.markdown])

    def test_example_button(self):
        page = self.open_page()
        page.button[0].click().run()
        self.assertIn("All done", [item.value for item in page.markdown])

    def test_password(self):
        page = self.open_page(APP_PASSWORD="secret")
        self.assertFalse(page.chat_input)
        page.text_input[0].set_value("wrong")
        page.button[0].click().run()
        self.assertFalse(page.chat_input)
        page.text_input[0].set_value("secret")
        page.button[0].click().run()
        self.assertTrue(page.chat_input)

    def test_missing_settings(self):
        page = self.open_page(DATABASE_URL="")
        self.assertIn("DATABASE_URL", page.error[0].value)
        self.assertFalse(page.chat_input)


if __name__ == "__main__":
    unittest.main()
