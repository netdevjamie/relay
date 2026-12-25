"""`relay dashboard`: who may ask, what it shows, and that every change goes
through the same checks as the command line."""

import json
import socket

import pytest

import dashboard_actions
import dashboard_server
import dashboard_view
import running
from tests.demo_fixtures import TASKS, Dashboard, replace_role, workspace

DESIGN, FIX = "add-command-line", "cap-slug-length"


@pytest.fixture(scope="module")
def shown(tmp_path_factory):
    """A finished task, one at a design gate and one never started by a role. Tests only read it."""
    made = workspace(tmp_path_factory.mktemp("shown"), "slugify", "paperplane")
    for name in (FIX, DESIGN):
        made.new_task(TASKS[name], "--start", "--auto", may_fail=True)
        made.relay("run", name)
    made.new_task(TASKS["escape-template-values"], "--start")
    with Dashboard(made) as dashboard:
        dashboard.made = made
        yield dashboard


@pytest.fixture
def waiting(tmp_path):
    """One task at a design gate, for tests that change it."""
    made = workspace(tmp_path, "slugify")
    made.new_task(TASKS[DESIGN], "--start", "--auto")
    made.relay("run", DESIGN)
    with Dashboard(made) as dashboard:
        dashboard.made = made
        yield dashboard


def choice(dashboard, name, **more):
    gate = dashboard.task(DESIGN)["gate"]
    return {"choice": name, "step": gate["step"], "gate": gate["kind"], "seen": gate["seen"], **more}


# --- who may ask ---------------------------------------------------------------

@pytest.mark.parametrize("headers", [
    {"X-Relay-Key": None}, {"X-Relay-Key": "wrong"}, {"X-Relay-Key": ""},
    {"Host": "evil.example"}, {"Host": "evil.example:7373"}, {"Origin": "https://evil.example"}, {"Origin": "null"}])
@pytest.mark.parametrize("path, body", [("/api/overview", None), (f"/api/tasks/{DESIGN}/run", {})])
def test_nobody_else_gets_an_answer(shown, headers, path, body):
    status, _, text = shown.request(path, body, headers)
    assert status == 403
    assert DESIGN not in text


def test_it_listens_on_this_computer_only(shown):
    port = int(shown.origin.rsplit(":", 1)[1])
    own = {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)} - {"127.0.0.1"}
    for address in own:
        with pytest.raises(OSError):
            socket.create_connection((address, port), timeout=1).close()


def test_the_page_may_load_only_its_own_files(shown):
    for path in dashboard_server.PAGE_FILES:
        status, headers, _ = shown.request(path, headers={"X-Relay-Key": None})
        assert status == 200
        assert "script-src 'self'" in headers["Content-Security-Policy"]
        assert "unsafe" not in headers["Content-Security-Policy"]
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]


def test_the_page_never_writes_markup():
    """Reports and repositories are untrusted. The page has no way to turn text into markup."""
    for name in ("app.js", "pages.js", "parts.js"):
        text = (dashboard_server.PAGE_DIR / name).read_text()
        for way in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "DOMParser"):
            assert way not in text, f"{name} uses {way}"


@pytest.mark.parametrize("path", ["/../relay.py", "/app.css/../../relay.py", "/api/tasks/..", "/api/tasks/../../x",
                                  "/api/tasks/%2e%2e", f"/api/tasks/{DESIGN}/reports/..%2F..%2Fconfig.yaml",
                                  f"/api/tasks/{DESIGN}/reports/run.yaml", "/api/nothing"])
def test_no_address_reaches_another_file(shown, path):
    status, _, text = shown.request(path)
    assert status in (400, 404) or json.loads(text)["blocks"] == []
    assert "persistence_backend" not in text and "import " not in text


@pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH", "OPTIONS"])
def test_only_get_and_post_are_answered(shown, method):
    assert shown.request("/api/overview", method=method)[0] == 405


@pytest.mark.parametrize("body, headers", [(b"{", None), (b"[]", None), (b"{}", {"Content-Type": "text/plain"}),
                                           (b"x" * (dashboard_server.MOST_BODY + 1), None), (b"[" * 100_000, None)])
def test_a_request_that_is_not_a_json_object_is_refused(shown, body, headers):
    try:
        status = shown.request(f"/api/tasks/{DESIGN}/note", body, headers)[0]
    except OSError:  # the server hung up on a body it will not read
        return
    assert status == 400


# --- what it shows ----------------------------------------------------------------

def test_the_overview_says_where_every_task_is(shown):
    tasks = {task["id"]: task for task in shown.get("/api/overview")["tasks"]}
    assert (tasks[FIX]["state"], tasks[DESIGN]["state"]) == ("done", "needs_you")
    assert tasks["escape-template-values"]["state"] == "handed_out"
    assert tasks[FIX]["track"] == [["builder", "bad"], ["builder", "ok"], ["reviewer", "ok"]]


def test_a_task_keeps_what_was_said_apart_from_what_relay_saw(shown):
    task = shown.task(FIX)
    first = task["steps"][0]
    assert (first["words"], first["run"]["outcome"]) == ("Ready for review", "failed")
    assert {event["source"] for event in task["timeline"]} == {"role", "relay"}
    assert task["readiness"][0]["state"] == "yes" and "run by Relay" in task["readiness"][0]["detail"]
    assert [line["state"] for line in task["readiness"] if line["label"] == "Security"] == ["unknown"]


def test_reports_and_changes_can_be_read(shown):
    assert shown.get(f"/api/tasks/{FIX}/reports/01-builder.md")["blocks"]
    changes = shown.get(f"/api/tasks/{FIX}/changes")
    assert {file["path"] for file in changes["files"]} == {"slugify.py", "test_slugify.py"}
    assert "+    return slug" in shown.get(f"/api/tasks/{FIX}/changes?file=slugify.py")["patch"]
    assert shown.get(f"/api/tasks/{FIX}/changes?file=../../relay.db")["patch"] == ""


def test_looking_changes_nothing(shown):
    ledger = shown.made.home / "relay.db"
    before = ledger.read_bytes()
    for path in ("/api/overview", "/api/activity", "/api/health", "/api/settings", f"/api/tasks/{DESIGN}"):
        shown.get(path)
    assert ledger.read_bytes() == before


def test_an_unchanged_answer_is_not_sent_again(shown):
    _, headers, _ = shown.request("/api/overview")
    assert shown.request("/api/overview", headers={"If-None-Match": headers["ETag"]})[0] == 304


def test_a_setting_that_looks_like_a_secret_is_hidden(monkeypatch, tmp_path):
    monkeypatch.setattr(dashboard_view.settings, "RELAY_HOME", tmp_path)
    shown = json.dumps(dashboard_view.settings_view({"some_api_key": "abc123", "max_retries": 3}))
    assert "abc123" not in shown and "some_api_key" in shown


def test_a_missing_ledger_is_said_and_not_made(tmp_path):
    made = workspace(tmp_path, "slugify")
    with Dashboard(made) as dashboard:
        for path in made.home.glob("relay.db*"):
            path.rename(path.with_name("away-" + path.name))
        status, _, text = dashboard.request("/api/overview")
        assert (status, json.loads(text)["error"]["code"]) == (503, "ledger_unavailable")
        assert not (made.home / "relay.db").exists()


# --- changing things ----------------------------------------------------------------

def test_an_approval_is_recorded_as_from_the_dashboard_and_not_as_verified(waiting):
    answer = waiting.post(f"/api/tasks/{DESIGN}/decide", choice(waiting, "approve", note="Go ahead."))
    assert answer["ok"], answer["output"]
    (approval,) = waiting.made.status(DESIGN)["approvals"]
    assert (approval["via"], approval["provenance"], approval["note"]) == ("dashboard", "unverified", "Go ahead.")
    assert waiting.state(DESIGN) == "handed_out"


def test_a_decision_on_evidence_that_changed_is_refused(waiting):
    sent = choice(waiting, "approve")
    report = waiting.made.home / "tasks" / DESIGN / "01-designer.md"
    report.write_text(report.read_text() + "\nOne more thing.\n")
    answer = waiting.post(f"/api/tasks/{DESIGN}/decide", sent)
    assert not answer["ok"] and "changed since you looked" in answer["output"]
    assert waiting.made.status(DESIGN)["approvals"] == []


def test_the_same_decision_twice_lands_once(waiting):
    sent = choice(waiting, "approve")
    assert waiting.post(f"/api/tasks/{DESIGN}/decide", sent)["ok"]
    assert not waiting.post(f"/api/tasks/{DESIGN}/decide", sent)["ok"]
    assert len(waiting.made.status(DESIGN)["approvals"]) == 1


def test_from_an_agents_dashboard_it_is_the_agents_decision(tmp_path):
    made = workspace(tmp_path, "slugify")
    made.new_task(TASKS[DESIGN], "--start", "--auto")
    made.relay("run", DESIGN)
    made.env["CLAUDECODE"] = "1"
    with Dashboard(made) as dashboard:
        assert dashboard.get("/api/overview")["agent_session"] == "Claude Code"
        dashboard.post(f"/api/tasks/{DESIGN}/decide", choice(dashboard, "approve"))
    assert made.status(DESIGN)["approvals"][0]["provenance"] == "agent_session"


@pytest.mark.parametrize("wrong", [{"choice": "--auto"}, {"choice": None}, {"step": "1"}, {"step": True}, {"gate": "x y"},
                                   {"seen": None}, {"seen": "--help"}, {"phase": "--auto"}, {"note": 5}, {"note": "a\0b"}])
def test_a_malformed_decision_runs_nothing(shown, wrong):
    status, _, _ = shown.request(f"/api/tasks/{DESIGN}/decide", {**choice(shown, "approve"), **wrong})
    assert status == 400
    assert shown.made.status(DESIGN)["approvals"] == []


def test_read_only_means_nothing_can_be_changed(tmp_path):
    made = workspace(tmp_path, "slugify")
    made.new_task(TASKS[DESIGN], "--start", "--auto")
    made.relay("run", DESIGN)
    with Dashboard(made, "--read-only") as dashboard:
        assert dashboard.get("/api/overview")["read_only"] is True
        assert dashboard.request(f"/api/tasks/{DESIGN}/decide", choice(dashboard, "approve"))[0] == 403
    assert made.status(DESIGN)["approvals"] == []


def test_from_a_new_task_to_a_finished_one(tmp_path):
    made = workspace(tmp_path, "slugify")
    with Dashboard(made) as dashboard:
        body = {"id": FIX, "project": "slugify", "title": "Cap it", "goal": "--looks-like-a-flag; $(touch x)",
                "criteria": ["--one", ""], "size": "fix", "risky": "no", "deploy": "no", "start": True}
        answer = dashboard.post("/api/tasks", body)
        assert answer["ok"], answer["output"]
        assert dashboard.wait_for(FIX, "done") == "done"
        task = dashboard.task(FIX)
        assert (task["title"], task["brief"]["criteria"]) == ("Cap it", ["--one"])


def test_a_running_role_is_seen_and_can_be_stopped(tmp_path):
    made = workspace(tmp_path, "slugify")
    replace_role(made, "exec sleep 60")
    made.new_task(TASKS[FIX], "--start")
    with Dashboard(made) as dashboard:
        assert dashboard.post(f"/api/tasks/{FIX}/run", {})["ok"]
        dashboard.wait_for(FIX, "running")
        assert not dashboard.post(f"/api/tasks/{FIX}/run", {})["ok"], "a second run was allowed"
        assert dashboard.post(f"/api/tasks/{FIX}/stop", {})["ok"]
        assert dashboard.wait_for(FIX, "stopped") == "stopped"


def test_a_second_run_is_refused_however_slow_the_machine(tmp_path, monkeypatch):
    """With no time to wait for the second command's own refusal."""
    monkeypatch.setattr(dashboard_actions.settings, "RELAY_HOME", tmp_path)
    monkeypatch.setattr(dashboard_actions.shutil, "which", lambda name: "/bin/true")
    monkeypatch.setattr(dashboard_actions, "START_SECONDS", 0)
    monkeypatch.setattr(dashboard_actions.subprocess, "Popen", lambda *a, **k: pytest.fail("a second run was started"))
    with running.this_process_recorded(tmp_path, None, ["run", FIX]):
        answer = dashboard_actions.start_run(FIX)
    assert not answer["ok"] and "another relay command is working on" in answer["output"]


def test_a_checkout_that_is_gone_is_a_stopped_task_with_a_reason(tmp_path):
    import shutil
    made = workspace(tmp_path, "slugify")
    made.new_task(TASKS[FIX], "--start")
    shutil.rmtree(made.status(FIX)["task"]["worktree_path"])
    with Dashboard(made) as dashboard:
        task = dashboard.task(FIX)
        assert task["state"] == "stopped" and "checkout folder is gone" in task["problem"]["text"]


def test_an_abort_needs_the_tasks_name_and_a_project_needs_a_folder():
    with pytest.raises(dashboard_actions.BadRequest):
        dashboard_actions.abort("a-task", {"confirm": "another"})
    with pytest.raises(dashboard_actions.BadRequest):
        dashboard_actions.add_project({"path": "relative/path"})


# --- words -----------------------------------------------------------------------------

def test_a_brief_with_nothing_in_it_is_still_a_brief():
    assert dashboard_view._parse_brief("") == {"title": None, "goal": [], "criteria": []}
    parsed = dashboard_view._parse_brief("# Task Brief: X\n## Goal\nDo it.\n## Acceptance criteria\n- [ ] one\n2. two\n")
    assert (parsed["title"], parsed["criteria"]) == ("X", ["one", "two"])


def test_every_event_has_words():
    import db
    for name in [value for key, value in vars(db).items() if key.startswith("EVENT_")]:
        source, words, _ = dashboard_view._event_words(name, "builder", 1, None, {})
        assert source in ("role", "relay", "decision") and words
