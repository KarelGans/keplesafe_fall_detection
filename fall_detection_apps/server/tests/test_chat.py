"""The dashboard's data assistant (decided 18 Dec), with OpenRouter replaced by a scripted fake: the model looks
things up with read-only tools (the dashboard's own GET endpoints), and nothing private leaves the server."""
import asyncio
import dataclasses
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from keplesafe import insights as ins
from keplesafe.chat import LOCAL_TOOLS, TOOLS, ChatAgent, scrub

from .test_dashboard import api, sim  # noqa: F401  (the module's simulated elders)


class ScriptedModel:
    """Answers each OpenRouter request with the next scripted message: tool calls, or a final text."""

    def __init__(self, *steps, status=200):
        self.steps, self.status, self.requests = list(steps), status, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "rate limited"}})
        step = self.steps.pop(0) if self.steps else "Done."
        if isinstance(step, str):
            message = {"role": "assistant", "content": step}
        else:
            message = {"role": "assistant", "content": "", "tool_calls": [
                {"id": f"call-{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
                for i, (name, args) in enumerate(step)]}
        return httpx.Response(200, json={"choices": [{"message": message}]})


def agent_for(sim, model) -> ChatAgent:  # noqa: F811
    cfg = dataclasses.replace(sim.cfg, openrouter_api_key="test-key", openrouter_model_chat="nvidia/test:free")
    agent = ChatAgent(cfg, sim.hub, transport=httpx.MockTransport(model))
    agent.attach(sim.local)
    return agent


def ask(agent, question):
    return asyncio.run(agent.ask([{"role": "user", "content": question}]))


def tool_results(model) -> list[str]:
    return [m["content"] for m in model.requests[-1]["messages"] if m["role"] == "tool"]


def test_it_looks_things_up_and_answers_with_the_tools_it_used(sim):  # noqa: F811
    model = ScriptedModel([("list_elders", {})], [("elder_nights", {"elder_id": "e-s05", "days": 7})],
                          "Li Ya-ting had bedroom movement after midnight on 5 of the last 7 nights.")
    out = ask(agent_for(sim, model), "Who sleeps badly?")
    assert out["reply"].startswith("Li Ya-ting had")
    assert [u["tool"] for u in out["used"]] == ["list_elders", "elder_nights"]
    assert out["model"] == "nvidia/test:free"
    first = model.requests[0]
    assert {t["function"]["name"] for t in first["tools"]} == set(TOOLS) | set(LOCAL_TOOLS)
    assert "Today is" in first["messages"][0]["content"]
    elders, nights = (json.loads(t) for t in tool_results(model))
    assert len(elders) == 16 and any(e["id"] == "e-s05" for e in elders)  # real data came back
    assert "error" not in nights and "night_active_min" in json.dumps(nights)


def test_nothing_private_leaves_the_server(sim):  # noqa: F811
    model = ScriptedModel([("elder_details", {"elder_id": "e-01"}), ("elder_visits", {"elder_id": "e-01"}),
                           ("list_elders", {})], "OK.")
    ask(agent_for(sim, model), "Tell me about Mei Lin")
    sent = json.dumps(model.requests)
    for private in ("Daxue", "+886", "886900000001", "Uses a walker", "Lin Hui"):
        assert private not in sent
    details = json.loads(tool_results(model)[0])
    assert "address" not in details and "contacts" not in details and "notes" not in details
    assert details["name"] == "Mei Lin" and "rooms" in details  # the useful parts stay


def test_scrub_removes_numbers_and_call_scripts():
    out = scrub({"phone": "+886 900 000 001", "calls": [{"name": "Hospital line", "phone": "+886900000002",
                                                          "message": "Mei Lin at 12 Daxue Rd may have fallen"}],
                 "text": "call +886-900-000-001 now", "phone_device": {"online": True}})
    assert out == {"calls": [{"name": "Hospital line"}], "text": "call [number removed] now",
                   "phone_device": {"online": True}}


def test_bad_arguments_come_back_as_an_error_the_model_can_read(sim):  # noqa: F811
    agent = agent_for(sim, ScriptedModel())
    assert asyncio.run(agent.run_tool("elder_details", {"elder_id": "../../secret"}))["error"].startswith("elder_id has")
    assert asyncio.run(agent.run_tool("elder_details", {}))["error"] == "elder_id is required"
    assert "No elder" in asyncio.run(agent.run_tool("elder_details", {"elder_id": "e-99"}))["error"]
    assert asyncio.run(agent.run_tool("drop_tables", {}))["error"].startswith("there is no tool")


def test_it_must_answer_after_the_last_lookup_round(sim):  # noqa: F811
    model = ScriptedModel(*[[("list_elders", {})]] * 5, "Here is what I found.")
    out = ask(agent_for(sim, model), "Loop forever")
    assert out["reply"] == "Here is what I found." and len(model.requests) == 6
    assert "tools" not in model.requests[-1]  # the last request can't ask for more lookups


@pytest.fixture
def with_agent(sim):  # noqa: F811
    before = sim.hub.chat

    def use(model):
        sim.hub.chat = agent_for(sim, model)
    yield use
    sim.hub.chat = before


def test_the_endpoint(sim, api, with_agent):  # noqa: F811
    r = api.post("/api/v1/chat", json={"messages": [{"role": "user", "content": "Hi"}]})
    assert r.status_code == 503 and r.json()["error"]["code"] == "assistant_off"  # no key in the tests' .env
    with_agent(ScriptedModel("Hello! Ask me about the elders."))
    r = api.post("/api/v1/chat", json={"messages": [{"role": "user", "content": "Hi"}]})
    assert r.status_code == 200 and r.json()["reply"] == "Hello! Ask me about the elders." and r.json()["used"] == []
    assert api.get("/api/v1/settings").json()["chat"] == {"enabled": True, "model": "nvidia/test:free"}
    r = api.post("/api/v1/chat", json={"messages": [{"role": "assistant", "content": "Hi"}]})
    assert r.status_code == 422
    with_agent(ScriptedModel(status=429))
    r = api.post("/api/v1/chat", json={"messages": [{"role": "user", "content": "Hi"}]})
    assert r.status_code == 502 and "429" in r.json()["error"]["message"]


def test_counts_are_exact_and_use_the_dashboards_definitions(sim):  # noqa: F811
    agent = agent_for(sim, ScriptedModel())
    out = asyncio.run(agent.run_tool("counts_by_elder", {"from": "2026-12-05", "to": "2026-12-11"}))
    where = "i.opened_at >= ? AND i.opened_at < ?"
    facts = ins.incident_facts(sim.hub, where, ("2026-12-05T00:00:00+08:00", "2026-12-12T00:00:00+08:00"))
    assert out["totals"]["false_alarms"] == ins.incident_numbers(facts)["false_alarms"] > 0
    assert sum(e["false_alarms"] for e in out["elders"]) == out["totals"]["false_alarms"]
    assert sum(e["detections"] for e in out["elders"]) == len(facts)
    hsu = next(e for e in out["elders"] if e["elder_id"] == "e-s11")  # the planted many-false-alarms case
    assert hsu["false_alarms"] >= 3 and hsu["name"] == "Hsu Wen-hsiung"
    assert asyncio.run(agent.run_tool("counts_by_elder", {"from": "2026-12-11", "to": "2026-12-01"}))["error"]


def test_warning_signals_show_the_planted_cases(sim):  # noqa: F811
    agent = agent_for(sim, ScriptedModel())
    everyone = asyncio.run(agent.run_tool("warning_signals", {}))
    assert len(everyone) == 16
    li = next(e for e in everyone if e["elder_id"] == "e-s05")
    assert "deep_night_bedroom_nights" in li["firing"]  # restless nights
    one = asyncio.run(agent.run_tool("warning_signals", {"elder_id": "e-s05"}))
    assert [e["elder_id"] for e in one] == ["e-s05"]
    assert asyncio.run(agent.run_tool("warning_signals", {"elder_id": "e-99"}))["error"] == "No elder e-99."
