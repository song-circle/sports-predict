"""생성형 AI 분석 리포트 — 예측 모델과 역할을 나눈다.

- 확률·통계 수치는 **예측 모델이 저장한 값(prediction.probs·features)에서만** 나온다. 코드가 그 값으로 facts 표를 만든다.
- LLM은 문장만 쓴다. 수치가 필요한 자리에는 `{{키}}` 자리표시자를 쓰고, 숫자를 직접 쓰면 안 된다.
- 검증기가 LLM 원문에서 자리표시자를 뺀 나머지에 숫자·퍼센트 기호가 하나라도 있거나, 모르는 키를 쓰면 리포트를 버린다(rejected).
  통과한 원문만 자리표시자를 facts 값으로 바꿔 게시한다. 그래서 게시된 리포트의 모든 숫자는 모델 기록과 1:1로 맞는다.
- 승률 문단(확률 표)은 LLM이 아니라 코드가 만든다.
- API 키가 없거나 검증에 두 번 실패하면 정해진 문장 틀(template)로 만든다.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

PLACEHOLDER = re.compile(r"\{\{\s*([a-z0-9_]+)(\.label)?\s*\}\}")   # {{키}} = 값, {{키.label}} = 설명(코드가 정한 문구)
FORBIDDEN = re.compile(r"[0-9０-９%％]")
LANGS = {"ko": "한국어", "en": "English", "ja": "日本語"}
MODEL = "claude-opus-5-5"

OUTCOME_LABEL = {
    "ko": {"home": "홈 승", "draw": "무승부", "away": "원정 승"},
    "en": {"home": "Home win", "draw": "Draw", "away": "Away win"},
    "ja": {"home": "ホーム勝利", "draw": "引き分け", "away": "アウェー勝利"},
}

# 종목별로 리포트에 내보낼 변수: (키, 포맷, ko 설명, en 설명, ja 설명)
F = {
    "football": [
        ("elo_diff", "{:+.0f}", "Elo 점수 차(홈−원정)", "Elo gap (home − away)", "Eloレーティング差(ホーム−アウェー)"),
        ("ppg_h", "{:.2f}", "홈팀 최근 6경기 경기당 승점", "Home points per game, last 6", "ホーム直近6試合の平均勝点"),
        ("ppg_a", "{:.2f}", "원정팀 최근 6경기 경기당 승점", "Away points per game, last 6", "アウェー直近6試合の平均勝点"),
        ("gf_h", "{:.2f}", "홈팀 최근 경기당 득점", "Home goals for per game", "ホーム平均得点"),
        ("ga_h", "{:.2f}", "홈팀 최근 경기당 실점", "Home goals against per game", "ホーム平均失点"),
        ("gf_a", "{:.2f}", "원정팀 최근 경기당 득점", "Away goals for per game", "アウェー平均得点"),
        ("ga_a", "{:.2f}", "원정팀 최근 경기당 실점", "Away goals against per game", "アウェー平均失点"),
        ("sot_for_h", "{:.1f}", "홈팀 경기당 유효 슈팅", "Home shots on target per game", "ホーム枠内シュート数"),
        ("sot_for_a", "{:.1f}", "원정팀 경기당 유효 슈팅", "Away shots on target per game", "アウェー枠内シュート数"),
        ("home_ppg_h", "{:.2f}", "홈팀 홈 경기 경기당 승점", "Home side's home PPG", "ホームでの平均勝点"),
        ("away_ppg_a", "{:.2f}", "원정팀 원정 경기 경기당 승점", "Away side's away PPG", "アウェーでの平均勝点"),
        ("h2h_n", "{:.0f}", "최근 맞대결 수", "Recent head-to-head meetings", "直近の対戦数"),
        ("lambda_h", "{:.2f}", "홈팀 기대 득점(포아송)", "Home expected goals (Poisson)", "ホーム期待得点"),
        ("lambda_a", "{:.2f}", "원정팀 기대 득점(포아송)", "Away expected goals (Poisson)", "アウェー期待得点"),
        ("rest_h", "{:.0f}", "홈팀 휴식일", "Home rest days", "ホーム休養日数"),
        ("rest_a", "{:.0f}", "원정팀 휴식일", "Away rest days", "アウェー休養日数"),
    ],
    "basketball": [
        ("elo_diff", "{:+.0f}", "Elo 점수 차(홈−원정)", "Elo gap (home − away)", "Elo差"),
        ("ortg_h", "{:.1f}", "홈팀 공격 레이팅(100소유권당 득점)", "Home offensive rating", "ホーム攻撃効率"),
        ("drtg_h", "{:.1f}", "홈팀 수비 레이팅(100소유권당 실점)", "Home defensive rating", "ホーム守備効率"),
        ("ortg_a", "{:.1f}", "원정팀 공격 레이팅", "Away offensive rating", "アウェー攻撃効率"),
        ("drtg_a", "{:.1f}", "원정팀 수비 레이팅", "Away defensive rating", "アウェー守備効率"),
        ("net_diff", "{:+.1f}", "순 레이팅 차(홈−원정)", "Net rating gap (home − away)", "ネットレーティング差"),
        ("pace_h", "{:.1f}", "홈팀 페이스(경기당 소유권)", "Home pace", "ホームのペース"),
        ("pace_a", "{:.1f}", "원정팀 페이스", "Away pace", "アウェーのペース"),
        ("miss_min_h", "{:.0f}", "홈팀 결장 로테이션 선수 평균 출전 시간 합(분)", "Home missing rotation minutes", "ホーム欠場選手の平均出場時間合計"),
        ("miss_min_a", "{:.0f}", "원정팀 결장 로테이션 선수 평균 출전 시간 합(분)", "Away missing rotation minutes", "アウェー欠場選手の平均出場時間合計"),
        ("miss_pts_h", "{:.1f}", "홈팀 결장 선수 평균 득점 합", "Home missing players' points per game", "ホーム欠場選手の平均得点合計"),
        ("miss_pts_a", "{:.1f}", "원정팀 결장 선수 평균 득점 합", "Away missing players' points per game", "アウェー欠場選手の平均得点合計"),
        ("rest_h", "{:.0f}", "홈팀 휴식일", "Home rest days", "ホーム休養日数"),
        ("rest_a", "{:.0f}", "원정팀 휴식일", "Away rest days", "アウェー休養日数"),
    ],
    "baseball": [
        ("elo_diff", "{:+.0f}", "Elo 점수 차(홈−원정)", "Elo gap (home − away)", "Elo差"),
        ("sp_fip_h", "{:.2f}", "홈 선발 투수 최근 FIP", "Home starter recent FIP", "ホーム先発の直近FIP"),
        ("sp_fip_a", "{:.2f}", "원정 선발 투수 최근 FIP", "Away starter recent FIP", "アウェー先発の直近FIP"),
        ("sp_ip_h", "{:.1f}", "홈 선발 평균 이닝", "Home starter innings per start", "ホーム先発の平均投球回"),
        ("sp_ip_a", "{:.1f}", "원정 선발 평균 이닝", "Away starter innings per start", "アウェー先発の平均投球回"),
        ("pen_fip_h", "{:.2f}", "홈 불펜 최근 FIP", "Home bullpen recent FIP", "ホームブルペンFIP"),
        ("pen_fip_a", "{:.2f}", "원정 불펜 최근 FIP", "Away bullpen recent FIP", "アウェーブルペンFIP"),
        ("pen_ip3_h", "{:.1f}", "홈 불펜 최근 3일 투구 이닝", "Home bullpen innings, last 3 days", "ホームブルペン直近3日の投球回"),
        ("pen_ip3_a", "{:.1f}", "원정 불펜 최근 3일 투구 이닝", "Away bullpen innings, last 3 days", "アウェーブルペン直近3日の投球回"),
        ("obp_h", "{:.3f}", "홈팀 최근 출루율", "Home recent OBP", "ホーム直近出塁率"),
        ("obp_a", "{:.3f}", "원정팀 최근 출루율", "Away recent OBP", "アウェー直近出塁率"),
        ("slg_h", "{:.3f}", "홈팀 최근 장타율", "Home recent SLG", "ホーム直近長打率"),
        ("slg_a", "{:.3f}", "원정팀 최근 장타율", "Away recent SLG", "アウェー直近長打率"),
    ],
    "volleyball": [
        ("elo_diff", "{:+.0f}", "Elo 점수 차(홈−원정)", "Elo gap (home − away)", "Elo差"),
        ("set_ratio_h", "{:.2f}", "홈팀 최근 세트 득실 비율", "Home recent set ratio", "ホーム直近セット率"),
        ("set_ratio_a", "{:.2f}", "원정팀 최근 세트 득실 비율", "Away recent set ratio", "アウェー直近セット率"),
        ("att_sr_h", "{:.1%}", "홈팀 공격 성공률", "Home attack success rate", "ホーム攻撃成功率"),
        ("att_sr_a", "{:.1%}", "원정팀 공격 성공률", "Away attack success rate", "アウェー攻撃成功率"),
        ("blk_ps_h", "{:.2f}", "홈팀 세트당 블로킹", "Home blocks per set", "ホームのセット当たりブロック"),
        ("blk_ps_a", "{:.2f}", "원정팀 세트당 블로킹", "Away blocks per set", "アウェーのセット当たりブロック"),
        ("ace_ps_h", "{:.2f}", "홈팀 세트당 서브 에이스", "Home aces per set", "ホームのセット当たりサービスエース"),
        ("ace_ps_a", "{:.2f}", "원정팀 세트당 서브 에이스", "Away aces per set", "アウェーのセット当たりサービスエース"),
        ("recv_h", "{:.1%}", "홈팀 리시브 효율", "Home reception efficiency", "ホームのレシーブ効率"),
        ("recv_a", "{:.1%}", "원정팀 리시브 효율", "Away reception efficiency", "アウェーのレシーブ効率"),
    ],
}


@dataclass
class Report:
    lang: str
    generator: str
    facts: dict
    draft: dict
    rendered: str
    validation: dict
    status: str


def build_facts(sport: str, probs: dict, features: dict, lang: str) -> dict:
    """리포트에 쓸 수 있는 값 전부. 키 → {"value": 표시 문자열, "label": 설명}."""
    ctx = features.get("_context", {})
    li = {"ko": 2, "en": 3, "ja": 4}[lang]
    facts = {
        "home": {"value": ctx.get("home", ""), "label": {"ko": "홈팀", "en": "home team", "ja": "ホーム"}[lang]},
        "away": {"value": ctx.get("away", ""), "label": {"ko": "원정팀", "en": "away team", "ja": "アウェー"}[lang]},
    }
    for o in ORDER:
        if o not in probs:
            continue
        p = probs[o]
        facts[f"p_{o}"] = {"value": f"{p:.0%}", "label": OUTCOME_LABEL[lang][o] + {"ko": " 확률", "en": " probability", "ja": "確率"}[lang]}
    for spec in F[sport]:
        key, fmt = spec[0], spec[1]
        v = features.get(key)
        if v is None:
            continue
        facts[key] = {"value": fmt.format(v), "label": spec[li]}
    return facts


def validate(draft: dict, facts: dict) -> dict:
    texts = [draft.get("headline", ""), draft.get("summary", "")] + [k.get("text", "") for k in draft.get("factors", [])]
    joined = "\n".join(texts)
    keys = [m.group(1) for m in PLACEHOLDER.finditer(joined)]
    unknown = sorted({k for k in keys if k not in facts})
    stripped = PLACEHOLDER.sub("", joined)
    digits = FORBIDDEN.findall(stripped)
    return {"ok": not unknown and not digits and bool(draft.get("summary")), "unknown_keys": unknown,
            "raw_numbers": "".join(digits)[:50], "placeholders_used": sorted(set(keys))}


ORDER = ["home", "draw", "away"]   # DB(jsonb)는 키를 정렬해 돌려주므로 표시 순서를 따로 둔다


def render(draft: dict, facts: dict, probs: dict, lang: str, by_llm: bool = True) -> str:
    sub = lambda s: PLACEHOLDER.sub(lambda m: str(facts[m.group(1)]["label" if m.group(2) else "value"]), s)   # noqa: E731
    head = {"ko": "모델 예측 확률", "en": "Model probabilities", "ja": "モデル予測確率"}[lang]
    lines = [f"# {sub(draft['headline'])}", "", f"**{head}**: " +
             " / ".join(f"{OUTCOME_LABEL[lang][o]} {facts[f'p_{o}']['value']}" for o in ORDER if o in probs), "", sub(draft["summary"]), ""]
    for k in draft.get("factors", []):
        lines.append(f"- {sub(k['text'])}")
    if by_llm:
        note = {"ko": "확률과 수치는 예측 모델 기록에서 그대로 옮겼고, 문장은 생성형 AI가 썼습니다.",
                "en": "Probabilities and figures are copied from the prediction model's record; the prose was written by generative AI.",
                "ja": "確率と数値は予測モデルの記録から転記し、文章は生成AIが作成しました。"}[lang]
    else:
        note = {"ko": "확률과 수치는 예측 모델 기록에서 그대로 옮겼습니다(정해진 문장 틀).",
                "en": "Probabilities and figures are copied from the prediction model's record (fixed template).",
                "ja": "確率と数値は予測モデルの記録から転記しました(定型文)。"}[lang]
    return "\n".join(lines + ["", f"_{note}_"])


SYSTEM = """You write short pre-match analysis notes for a sports prediction service.
A statistical model has already produced the probabilities and statistics. You never produce numbers yourself.

Rules:
- Every number, percentage, count or statistic must be written as a placeholder {{key}} using only keys from the FACTS table. Never type a digit or a percent sign yourself, not even in team names, dates or ordinal words like "1st".
- Refer to the teams only as {{home}} and {{away}}. To name a statistic you may write {{key.label}}, which is replaced by its description.
- Do not state or imply a probability that differs from the model's. Do not add injuries, news, players or history that are not in FACTS.
- Explain which facts favour which side and why they matter in this sport, in plain language for fans.
- Write in the requested language. headline: one line. summary: two to four sentences. factors: two to four bullet sentences, each built on at least one placeholder."""

SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "summary": {"type": "string"},
        "factors": {"type": "array", "items": {"type": "object", "properties": {"text": {"type": "string"}},
                                               "required": ["text"], "additionalProperties": False}},
    },
    "required": ["headline", "summary", "factors"],
    "additionalProperties": False,
}


def llm_draft(client, sport: str, facts: dict, lang: str, feedback: str | None = None) -> dict:
    table = "\n".join(f"{k}: {v['label']} = {v['value']}" for k, v in facts.items())
    content = f"Sport: {sport}\nLanguage: {LANGS[lang]}\n\nFACTS (key: meaning = value)\n{table}"
    if feedback:
        content += f"\n\nYour previous draft was rejected: {feedback}. Rewrite it following the rules."
    resp = client.beta.messages.create(
        model=MODEL, max_tokens=4000, system=SYSTEM,
        messages=[{"role": "user", "content": content}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("model refused")
    text = next(b.text for b in resp.content if b.type == "text")
    return json.loads(text)


def template_draft(sport: str, facts: dict, probs: dict, lang: str) -> dict:
    """LLM 없이 만드는 정해진 문장. 수치는 마찬가지로 자리표시자만 쓴다."""
    fav = max(probs, key=probs.get)
    side = {"home": "{{home}}", "away": "{{away}}", "draw": None}[fav]
    keys = [s[0] for s in F[sport] if s[0] in facts][:4]
    if lang == "ko":
        headline = f"{{{{home}}}} 대 {{{{away}}}}: " + (f"모델은 {side} 쪽으로 기운다" if side else "모델은 팽팽한 경기로 본다")
        summary = f"예측 모델이 가장 높게 본 결과는 {OUTCOME_LABEL[lang][fav]}({{{{p_{fav}}}}})입니다."
        factors = [{"text": f"{{{{{k}.label}}}}: {{{{{k}}}}}"} for k in keys]
    elif lang == "ja":
        headline = "{{home}} 対 {{away}}: " + (f"モデルは{side}を優勢と予測" if side else "モデルは接戦と予測")
        summary = f"予測モデルが最も高く見た結果は{OUTCOME_LABEL[lang][fav]}({{{{p_{fav}}}}})です。"
        factors = [{"text": f"{{{{{k}.label}}}}: {{{{{k}}}}}"} for k in keys]
    else:
        headline = "{{home}} vs {{away}}: " + (f"the model leans to {side}" if side else "the model sees a close match")
        summary = f"The model's most likely outcome is {OUTCOME_LABEL[lang][fav].lower()} ({{{{p_{fav}}}}})."
        factors = [{"text": f"{{{{{k}.label}}}}: {{{{{k}}}}}"} for k in keys]
    return {"headline": headline, "summary": summary, "factors": factors}


def make_report(sport: str, probs: dict, features: dict, lang: str, client=None) -> Report:
    facts = build_facts(sport, probs, features, lang)
    if client is not None:
        feedback = None
        for _ in range(2):
            draft = llm_draft(client, sport, facts, lang, feedback)
            v = validate(draft, facts)
            if v["ok"]:
                return Report(lang, f"llm:{MODEL}", facts, draft, render(draft, facts, probs, lang), v, "published")
            feedback = f"unknown keys {v['unknown_keys']}, typed numbers '{v['raw_numbers']}'"
    draft = template_draft(sport, facts, probs, lang)
    v = validate(draft, facts)
    return Report(lang, "template", facts, draft, render(draft, facts, probs, lang, by_llm=False), v,
                  "published" if v["ok"] else "rejected")


def default_client():
    """ANTHROPIC_API_KEY(또는 ant auth 로그인)가 있으면 Claude 클라이언트, 없으면 None(문장 틀 사용)."""
    if os.environ.get("REPORT_LLM", "1") == "0":
        return None
    try:
        import anthropic
        client = anthropic.Anthropic()
        return client if (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or
                          os.environ.get("REPORT_LLM") == "1") else None
    except Exception:
        return None


def generate(conn, langs: list[str], client=None, limit: int = 50) -> dict:
    """리포트가 없는 예측(경기 전)에 언어별 리포트를 만든다."""
    rows = conn.execute(
        """SELECT p.id, m.sport, p.probs, p.features FROM prediction p JOIN match m ON m.id = p.match_id
           WHERE m.kickoff_at > now() ORDER BY m.kickoff_at LIMIT %s""", (limit,)).fetchall()
    made = {"published": 0, "rejected": 0, "skipped": 0}
    for r in rows:
        for lang in langs:
            exists = conn.execute("SELECT 1 FROM report WHERE prediction_id = %s AND lang = %s AND status = 'published'",
                                  (r["id"], lang)).fetchone()
            if exists:
                made["skipped"] += 1
                continue
            rep = make_report(r["sport"], r["probs"], r["features"], lang, client)
            conn.execute(
                """INSERT INTO report (prediction_id, lang, generator, facts, draft, rendered, validation, status)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (prediction_id, lang, generator) DO NOTHING""",
                (r["id"], lang, rep.generator, json.dumps(rep.facts, ensure_ascii=False), json.dumps(rep.draft, ensure_ascii=False),
                 rep.rendered, json.dumps(rep.validation, ensure_ascii=False), rep.status),
            )
            made[rep.status] += 1
        conn.commit()
    return made
