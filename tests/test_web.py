"""The local web server and the Claude Desktop tool server. No network, model or database."""

from __future__ import annotations

import json
import threading

import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient

from mra.config import Settings
from mra.db.memory import MemoryRepo
from mra.mcp_server import ToolServer
from mra.sources import nse
from mra.tools.context import ToolContext
from mra.tracing.recorder import Recorder
from mra.web.app import create_app
from mra.web.keys import InvalidKey, KeyStore

from .conftest import NOW, fixture_text, make_fetcher
from .fakes import FakeModel, call, say, use

KEY = "sk-ant-api03-" + "x" * 40
LOCAL = "http://127.0.0.1:8000"


def settings(**overrides) -> Settings:
    base = dict(
        database_url="unused", user_agent="t", model="claude-opus-5-5", effort="medium",
        run_budget_usd=0.5, gnews_api_key=None,
    )  # fmt: skip
    return Settings(**{**base, **overrides})


def no_network(request):
    raise AssertionError(f"unexpected request to {request.url}")


@pytest.fixture
def repo():
    repo = MemoryRepo()
    repo.upsert_companies(nse.parse_equity_list(fixture_text("equity_list.csv")))
    repo.add_announcements(
        nse.parse_announcements(fixture_text("announcements.xml"), repo.all_companies())
    )
    return repo


def make_client(repo, model_factory=None, keys=None, **kw) -> TestClient:
    app = create_app(
        settings(**kw), lambda: repo, fetcher=make_fetcher(no_network),
        model_factory=model_factory, keys=keys,
    )  # fmt: skip
    return TestClient(app, base_url=LOCAL)


def scripted(*responses):
    return lambda api_key: FakeModel(*responses)


def events(response) -> list[dict]:
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


# --- who may talk to the server ----------------------------------------------------------


def test_requests_from_other_hosts_or_other_sites_are_refused(repo):
    client = make_client(repo)
    assert client.get("/api/status").status_code == 200
    assert client.get("/api/status", headers={"Host": "evil.example"}).status_code == 403
    cross_site = client.post(
        "/api/ask", json={"question": "hello there"}, headers={"Origin": "https://evil.example"}
    )
    assert cross_site.status_code == 403
    same_site = client.get("/api/status", headers={"Origin": "http://localhost:8000"})
    assert same_site.status_code == 200


def test_the_dashboard_refuses_to_listen_on_a_public_address(capsys):
    from mra.cli import serve_dashboard

    assert serve_dashboard(settings(), make_fetcher(no_network), "0.0.0.0", 8000) == 2
    assert "non-local" in capsys.readouterr().err


def test_the_page_and_its_files_are_served(repo):
    client = make_client(repo)
    page = client.get("/")
    assert page.status_code == 200 and "<title>Market Research Agent</title>" in page.text
    for name in ("app.js", "app.css"):
        assert client.get(f"/static/{name}").status_code == 200
    script = client.get("/static/app.js").text
    # Untrusted text (answers, headlines) must never be parsed as HTML.
    for unsafe in (".innerHTML", ".outerHTML", "insertAdjacentHTML", "document.write"):
        assert unsafe not in script, unsafe


# --- asking ------------------------------------------------------------------------------


def test_asking_streams_steps_then_an_answer_with_real_token_counts(repo):
    model = scripted(
        call(use("t1", "get_announcements", symbol="GLENMARK", days=7)),
        say("Glenmark filed a press release [S1]."),
    )
    client = make_client(repo, model_factory=model)
    response = client.post("/api/ask", json={"question": "What did Glenmark announce?"})
    got = events(response)

    assert got[0]["type"] == "start"
    kinds = [(e["kind"], e["name"]) for e in got if e["type"] == "step"]
    assert ("tool", "get_announcements") in kinds and ("verify", "citations") in kinds
    tool_step = next(e for e in got if e.get("name") == "get_announcements")
    assert tool_step["detail"] == {"symbol": "GLENMARK", "days": 7}

    done = got[-1]
    assert done["type"] == "done" and done["status"] == "ok"
    assert done["sources"][0]["id"] == "S1" and done["sources"][0]["url"].startswith("https://")
    run = done["run"]
    assert (run["input_tokens"], run["output_tokens"]) == (200, 100)  # 2 calls x (100 in, 50 out)
    assert run["cost_usd"] > 0

    # The same numbers come back from the stored run.
    stored = client.get("/api/usage/runs").json()[0]
    assert stored["id"] == run["id"] and stored["input_tokens"] == 200


def test_credentials_missing_is_reported_as_an_event_not_a_crash(repo):
    def factory(api_key):
        raise TypeError("Could not resolve authentication method")

    got = events(
        make_client(repo, model_factory=factory).post("/api/ask", json={"question": "hi there"})
    )
    assert got[-1]["type"] == "error" and "Connect" in got[-1]["message"]


def test_only_one_question_runs_at_a_time(repo):
    release, started = threading.Event(), threading.Event()

    class Blocking(FakeModel):
        def create(self, **kwargs):
            started.set()
            release.wait(5)
            return super().create(**kwargs)

    client = make_client(repo, model_factory=lambda k: Blocking(say("Nothing to report.")))
    first: list = []
    thread = threading.Thread(
        target=lambda: first.append(client.post("/api/ask", json={"question": "first one"}))
    )
    thread.start()
    assert started.wait(5)
    second = client.post("/api/ask", json={"question": "second one"})
    assert second.status_code == 409
    release.set()
    thread.join(5)
    assert events(first[0])[-1]["type"] == "done"
    # and the next question is accepted again
    again = make_client(repo, model_factory=scripted(say("ok.")))
    assert again.post("/api/ask", json={"question": "third one"}).status_code == 200


def test_questions_must_be_a_sensible_length(repo):
    client = make_client(repo)
    assert client.post("/api/ask", json={"question": "hi"}).status_code == 422
    assert client.post("/api/ask", json={"question": "x" * 1001}).status_code == 422


# --- usage and data -----------------------------------------------------------------------


def test_usage_pages_say_nothing_has_run_yet_instead_of_inventing_numbers(repo):
    client = make_client(repo)
    totals = client.get("/api/usage/summary").json()
    assert totals["totals"]["runs"] == 0 and totals["by_model"] == []
    daily = client.get("/api/usage/daily?days=30").json()
    assert len(daily) == 30 and all(d["runs"] == 0 and d["cost_usd"] == 0 for d in daily)
    assert client.get("/api/usage/runs").json() == []
    assert client.get("/api/usage/runs/not-a-uuid").status_code == 404


def test_usage_totals_add_up_the_stored_runs(repo):
    client = make_client(repo, model_factory=scripted(say("One."), say("Two.")))
    for question in ("first question", "second question"):
        client.post("/api/ask", json={"question": question})
    summary = client.get("/api/usage/summary").json()
    runs = client.get("/api/usage/runs").json()
    assert len(runs) == 2
    assert summary["totals"]["runs"] == 2
    assert summary["totals"]["input_tokens"] == sum(r["input_tokens"] for r in runs)
    assert summary["totals"]["cost_usd"] == pytest.approx(sum(r["cost_usd"] for r in runs))
    assert (
        summary["by_model"][0]["model"] == "claude-opus-5-5" and summary["by_model"][0]["runs"] == 2
    )
    assert sum(d["runs"] for d in client.get("/api/usage/daily?days=7").json()) == 2
    detail = client.get(f"/api/usage/runs/{runs[0]['id']}").json()
    assert detail["answer"] in ("One.", "Two.") and detail["spans"][0]["kind"] == "model"
    status = client.get("/api/status").json()
    assert status["today"]["runs"] == 2 and status["today"]["cost_usd"] == pytest.approx(
        summary["totals"]["cost_usd"]
    )


def test_data_page_reports_what_is_stored_and_the_news_source(repo):
    data = make_client(repo).get("/api/data").json()
    assert data["companies"] > 0 and data["announcements"]["count"] == 4
    assert data["news"]["source"] == "GDELT" and data["news"]["enabled"] is False
    with_key = make_client(repo, gnews_api_key="g-key").get("/api/data").json()
    assert with_key["news"] == {"source": "GNews", "enabled": True, "calls_today": 0, "limit": 100}
    assert "g-key" not in json.dumps(with_key)


# --- keys ---------------------------------------------------------------------------------


def test_a_typed_key_is_used_but_never_shown_back(repo):
    seen = []

    def factory(api_key):
        seen.append(api_key)
        return FakeModel(say("Fine."))

    keys = KeyStore()
    client = make_client(repo, model_factory=factory, keys=keys)
    assert client.put("/api/connection", json={"api_key": "not-a-key"}).status_code == 422
    saved = client.put("/api/connection", json={"api_key": KEY})
    assert saved.json() == {"source": "typed", "hint": "xxxx"}

    client.post("/api/ask", json={"question": "use the key"})
    assert seen == [KEY]

    for path in ("/api/connection", "/api/status", "/api/connection/desktop", "/api/data",
                 "/api/usage/summary", "/api/usage/runs", "/api/connection/test"):  # fmt: skip
        body = client.post(path).text if path.endswith("test") else client.get(path).text
        assert KEY not in body and "x" * 20 not in body, path

    assert client.delete("/api/connection").json()["source"] != "typed"
    assert keys.key_for_client() is None


def test_key_store_rules(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    store = KeyStore()
    assert store.status() == {"source": "default", "hint": None}
    for bad in ("", "sk-ant-short", "sk-ant-" + "a b" * 15, "other-" + "x" * 40):
        with pytest.raises(InvalidKey):
            store.set(bad)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-envkey-abcd")
    assert store.status() == {"source": "environment", "hint": "abcd"}


def test_connection_test_reports_without_a_prompt_and_without_the_key(repo, monkeypatch):
    class Models:
        def retrieve(self, name):
            return type("Info", (), {"display_name": "Claude Opus 5.5"})()

    class Good:
        def __init__(self, api_key=None):
            self.models = Models()

    monkeypatch.setattr("mra.web.app.anthropic.Anthropic", Good)
    assert make_client(repo).post("/api/connection/test").json() == {
        "ok": True, "message": "Connected. Claude Opus 5.5 is ready.",
    }  # fmt: skip

    class NoCredentials:
        def __init__(self, api_key=None):
            raise TypeError("Could not resolve authentication method")

    monkeypatch.setattr("mra.web.app.anthropic.Anthropic", NoCredentials)
    result = make_client(repo).post("/api/connection/test").json()
    assert result["ok"] is False and "No credential" in result["message"]

    class Rejected:
        def __init__(self, api_key=None):
            raise anthropic.AuthenticationError(
                "bad",
                response=httpx.Response(401, request=httpx.Request("GET", "https://x")),
                body=None,
            )

    monkeypatch.setattr("mra.web.app.anthropic.Anthropic", Rejected)
    assert "rejected" in make_client(repo).post("/api/connection/test").json()["message"]


def test_desktop_setup_gives_a_config_for_exactly_the_five_tools(repo):
    info = make_client(repo).get("/api/connection/desktop").json()
    server = info["snippet"]["mcpServers"]["market-research"]
    assert server["args"][-2:] == ["mra", "mcp"] and "--directory" in server["args"]
    assert info["tools"] == [
        "resolve_company", "get_announcements", "get_news", "get_market_data", "search_filings",
    ]  # fmt: skip
    assert "not counted" in info["note"]


# --- Claude Desktop tool server -----------------------------------------------------------


def test_tool_server_lists_the_five_read_only_tools_and_keeps_source_ids_unique(repo):
    ctx = ToolContext(repo=repo, fetcher=make_fetcher(no_network), now=lambda: NOW)
    server = ToolServer(ctx)
    assert [t.name for t in server.list_tools()] == [
        "resolve_company", "get_announcements", "get_news", "get_market_data", "search_filings",
    ]  # fmt: skip
    first = server.call("get_announcements", {"symbol": "JINDALPOLY", "days": 7})
    second = server.call("get_announcements", {"symbol": "GLENMARK", "days": 7})
    assert not first.is_error
    first_ids = [w for w in first.content[0].text.split() if w.startswith("[S")]
    second_ids = [w for w in second.content[0].text.split() if w.startswith("[S")]
    assert first_ids and second_ids and not set(first_ids) & set(second_ids)
    unknown = server.call("drop_tables", {})
    assert unknown.is_error and "no tool named" in unknown.content[0].text


# --- hooks and repo numbers ---------------------------------------------------------------


def test_recorder_reports_each_step_and_survives_a_failing_listener():
    seen = []
    recorder = Recorder("m", "medium", on_span=seen.append)
    with recorder.span("tool", "a"):
        pass
    assert [s.name for s in seen] == ["a"]

    def broken(_span):
        raise RuntimeError("display problem")

    quiet = Recorder("m", "medium", on_span=broken)
    with quiet.span("tool", "b"):
        pass
    assert quiet.finish("q", "a", "ok")[1][0].name == "b"
