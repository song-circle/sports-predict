"""리포트 검증기: LLM이 숫자를 직접 쓰거나 없는 키를 쓰면 버리고, 게시본의 숫자는 모두 모델 기록에서 온다."""
import json
import re
from types import SimpleNamespace

from sportspred import report

PROBS = {"home": 0.47, "draw": 0.27, "away": 0.26}
FEATS = {"elo_diff": 52.4, "ppg_h": 2.1, "ppg_a": 1.0, "lambda_h": 1.71, "lambda_a": 0.93,
         "_context": {"home": "Arsenal", "away": "Everton"}}


class FakeClient:
    """정해 둔 원문을 차례로 돌려주는 가짜 Claude 클라이언트."""

    def __init__(self, drafts):
        self.drafts = list(drafts)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        text = json.dumps(self.drafts.pop(0))
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])


GOOD = {"headline": "{{home}} favoured against {{away}}",
        "summary": "{{home}} carry an Elo edge of {{elo_diff}} and score {{lambda_h}} expected goals.",
        "factors": [{"text": "{{ppg_h.label}}: {{ppg_h}}"}]}
BAD_NUMBER = {"headline": "{{home}} win 70% of the time", "summary": "Strong form.", "factors": []}
BAD_KEY = {"headline": "{{home}}", "summary": "Injury list {{injuries}}.", "factors": []}


def test_validator_rejects_typed_numbers_and_unknown_keys():
    facts = report.build_facts("football", PROBS, FEATS, "en")
    assert report.validate(GOOD, facts)["ok"]
    v = report.validate(BAD_NUMBER, facts)
    assert not v["ok"] and "7" in v["raw_numbers"]
    v = report.validate(BAD_KEY, facts)
    assert not v["ok"] and v["unknown_keys"] == ["injuries"]


def test_published_numbers_all_come_from_facts():
    client = FakeClient([GOOD])
    rep = report.make_report("football", PROBS, FEATS, "en", client)
    assert rep.status == "published" and rep.generator.startswith("llm:")
    allowed = {f["value"] for f in rep.facts.values()} | {f["label"] for f in rep.facts.values()}
    body = rep.rendered.rsplit("\n", 1)[0]
    for num in re.findall(r"[+-]?\d+(?:\.\d+)?%?", body):
        assert any(num in a for a in allowed), num
    assert "47%" in rep.rendered and "+52" in rep.rendered


def test_bad_draft_is_retried_then_falls_back_to_template():
    client = FakeClient([BAD_NUMBER, BAD_KEY])
    rep = report.make_report("football", PROBS, FEATS, "ko", client)
    assert len(client.calls) == 2
    assert rep.generator == "template" and rep.status == "published"
    assert "Arsenal" in rep.rendered and "47%" in rep.rendered


def test_templates_valid_in_every_language_and_sport():
    feats = {"_context": {"home": "A", "away": "B"}, "elo_diff": 10.0, "ortg_h": 115.0, "sp_fip_h": 3.5, "att_sr_h": 0.5}
    for sport, probs in (("football", PROBS), ("basketball", {"home": 0.6, "away": 0.4}),
                         ("baseball", {"home": 0.55, "away": 0.45}), ("volleyball", {"home": 0.3, "away": 0.7})):
        for lang in report.LANGS:
            rep = report.make_report(sport, probs, feats, lang)
            assert rep.status == "published", (sport, lang, rep.validation)
