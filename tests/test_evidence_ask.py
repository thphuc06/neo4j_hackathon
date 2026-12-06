from types import SimpleNamespace

from shipset.evidence import load_public_case
from shipset.evidence_ask import answer_evidence


def test_evidence_agent_reads_real_documents_and_accepts_only_retrieved_sources(store):
    load_public_case(store)
    key = "public:OOLU2761862930"
    source = f"{key}/bill-of-lading"
    calls = []

    def reply(**request):
        messages = request["messages"]
        calls.append(messages)
        if len(calls) == 1:
            block = SimpleNamespace(type="tool_use", id="list", name="list_real_cases", input={})
        elif len(calls) == 2:
            block = SimpleNamespace(type="tool_use", id="case", name="inspect_real_case",
                                    input={"case_key": key})
        else:
            result = messages[-1]["content"][0]["content"]
            cited = next(item for item in result if item["source"] == source)
            assert "OOLJVC6382" in cited["content"][0]["text"]
            block = SimpleNamespace(type="text", text="The B/L lists OOLJVC6382.", citations=[
                SimpleNamespace(source=source), SimpleNamespace(source="unretrieved"),
            ])
        return SimpleNamespace(content=[block], stop_reason="end_turn")

    client = SimpleNamespace(messages=SimpleNamespace(create=reply))
    out = answer_evidence(store, "What was the declared seal?", client=client)
    assert out["status"] == "answered"
    assert [step["tool"] for step in out["steps"]] == ["list_real_cases", "inspect_real_case"]
    assert list(out["sources"]) == [source]
    assert out["sources"][source]["url"].endswith("#page=106")
