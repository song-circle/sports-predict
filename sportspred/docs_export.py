"""DB의 백테스트·실전 예측 기록을 문서(docs/backtest-report.md, docs/prediction-log.md)로 내보낸다.
문서의 숫자는 손으로 쓰지 않고 이 스크립트로만 갱신한다."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from sportspred.models import registry

SPORT_KO = {"football": "축구", "basketball": "농구", "baseball": "야구", "volleyball": "배구"}
DOCS = Path(__file__).resolve().parent.parent / "docs"


def _f(v, d=4):
    return "-" if v is None else f"{v:.{d}f}"


def _p(v, d=1):
    return "-" if v is None else f"{v * 100:.{d}f}%"


def backtest_report(conn) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out = [f"# 백테스트 보고서", "", f"_자동 생성: `python -m sportspred export-docs` ({now}). 손으로 고치지 않는다._", "",
           "방법: 시즌 단위 walk-forward(시즌 S는 S 시작 전에 끝난 경기로만 학습), 첫 시즌은 burn-in으로 학습 제외. "
           "Brier·Log Loss·ECE·RPS는 낮을수록, 정확도는 높을수록 좋다. 시장 배당은 경기 전 배당의 역수를 합 1로 맞춘 확률(마진 제거).", ""]
    for sport in SPORT_KO:
        runs = conn.execute(
            """SELECT DISTINCT ON (mo.name, mo.version) b.*, mo.name, mo.version, mo.algorithm
               FROM backtest_run b JOIN model mo ON mo.id = b.model_id WHERE mo.sport = %s
               ORDER BY mo.name, mo.version, b.id DESC""", (sport,)).fetchall()
        if not runs:
            continue
        runs.sort(key=lambda r: r["metrics"]["brier"])
        prim = registry.primary(sport)
        out += [f"## {SPORT_KO[sport]}", "",
                f"검증 기간 {min(r['test_from'] for r in runs)} ~ {max(r['test_to'] for r in runs)}, 대표 모델 `{prim.name}` v{prim.version}.", "",
                "| 모델 | 설명 | 검증 경기 | 정확도 | Brier | Log Loss | ECE | RPS |", "|---|---|---:|---:|---:|---:|---:|---:|"]
        for r in runs:
            m = r["metrics"]
            out.append(f"| `{r['name']}` v{r['version']} | {r['algorithm']} | {r['n_matches']:,} | {_p(m['accuracy'])} | {_f(m['brier'])} | "
                       f"{_f(m['log_loss'])} | {_f(m['ece'])} | {_f(m.get('rps'))} |")
        pr = next((r for r in runs if r["name"] == prim.name and r["version"] == prim.version), runs[0])
        bl = pr["baselines"]
        if bl.get("market_pre_odds"):
            a, b = bl["model_on_same_matches"], bl["market_pre_odds"]
            out += ["", f"**시장 배당과 비교**(배당이 있는 같은 {a['n']:,}경기): 모델 정확도 {_p(a['accuracy'])}·Brier {_f(a['brier'])} / "
                        f"시장 {_p(b['accuracy'])}·Brier {_f(b['brier'])}. 시장과의 Brier 차이 {b['brier'] - a['brier']:+.4f}(양수면 모델이 낫다)."]
        out += ["", f"### `{pr['name']}` 시즌별", "", "| 시즌 | 학습 경기 | 검증 경기 | 정확도 | Brier | Log Loss |", "|---|---:|---:|---:|---:|---:|"]
        for s, m in pr["by_season"].items():
            out.append(f"| {s} | {m['train_n']:,} | {m['n']:,} | {_p(m['accuracy'])} | {_f(m['brier'])} | {_f(m['log_loss'])} |")
        out += ["", f"### `{pr['name']}` 보정(예측 확률 구간별 실제 비율)", "", "| 결과 | 구간 | 경기 | 예측 평균 | 실제 비율 |", "|---|---|---:|---:|---:|"]
        for o, bins in pr["calibration"].items():
            for b in bins:
                if b["n"] >= 30:
                    out.append(f"| {o} | {b['bin']} | {b['n']:,} | {_p(b['predicted'])} | {_p(b['observed'])} |")
        out.append("")
    return "\n".join(out)


def prediction_log(conn, limit: int = 300) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    summary = conn.execute(
        """SELECT sport, model, version, count(*) AS n, count(settled_at) AS settled, avg(correct::int) AS acc,
                  avg(brier) AS brier, avg(log_loss) AS ll, min(predicted_at) AS first
           FROM prediction_vs_result GROUP BY 1, 2, 3 ORDER BY 1""").fetchall()
    rows = conn.execute("SELECT * FROM prediction_vs_result ORDER BY kickoff_at DESC LIMIT %s", (limit,)).fetchall()
    out = ["# 실전 예측 vs 실제 결과", "", f"_자동 생성: `python -m sportspred export-docs` ({now})._", "",
           "예측은 경기 시작 전에 DB에 저장되고 고칠 수 없다(저장 시각은 DB가 찍는다). 경기가 끝나면 `settle`이 채점한다.", "",
           "| 종목 | 모델 | 예측 | 채점 | 정확도 | Brier | Log Loss | 기록 시작 |", "|---|---|---:|---:|---:|---:|---:|---|"]
    for s in summary:
        out.append(f"| {SPORT_KO[s['sport']]} | `{s['model']}` v{s['version']} | {s['n']} | {s['settled']} | {_p(s['acc'])} | "
                   f"{_f(s['brier'])} | {_f(s['ll'])} | {s['first']:%Y-%m-%d} |")
    out += ["", f"## 경기별(최근 {limit}건)", "", "| 경기 시각(UTC) | 종목 | 대진 | 예측 확률 | 예측 저장(UTC) | 점수 | 결과 | 판정 |",
            "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        probs = " / ".join(f"{k} {v * 100:.0f}%" for k, v in r["probs"].items())
        res = f"{r['home_score']}:{r['away_score']}" if r["outcome"] else r["status"]
        judge = ("적중" if r["correct"] else "빗나감") if r["outcome"] else ""
        out.append(f"| {r['kickoff_at'].astimezone(timezone.utc):%Y-%m-%d %H:%M} | {SPORT_KO[r['sport']]} | {r['home']} vs {r['away']} | {probs} | "
                   f"{r['predicted_at'].astimezone(timezone.utc):%m-%d %H:%M} | {res} | {r['outcome'] or ''} | {judge} |")
    return "\n".join(out) + "\n"


def readme_summary(conn) -> str:
    rows = ["| 종목 | 결과 | 대표 모델 | 검증 경기(시즌) | 정확도 | Brier | 기준선 Brier(결과 비율) | 시장 배당 Brier(같은 경기) |",
            "|---|---|---|---:|---:|---:|---:|---:|"]
    what = {"football": "홈/무/원정", "basketball": "승패", "baseball": "승패", "volleyball": "승패"}
    for sport in SPORT_KO:
        prim = registry.primary(sport)
        r = conn.execute(
            """SELECT b.* FROM backtest_run b JOIN model mo ON mo.id = b.model_id
               WHERE mo.sport = %s AND mo.name = %s AND mo.version = %s ORDER BY b.id DESC LIMIT 1""",
            (sport, prim.name, prim.version)).fetchone()
        base = conn.execute(
            """SELECT b.metrics FROM backtest_run b JOIN model mo ON mo.id = b.model_id
               WHERE mo.sport = %s AND mo.name = 'base_rate' ORDER BY b.id DESC LIMIT 1""", (sport,)).fetchone()
        if not r:
            continue
        m, mk = r["metrics"], r["baselines"].get("market_pre_odds")
        mk_txt = f"{_f(mk['brier'])} (모델 {_f(r['baselines']['model_on_same_matches']['brier'])}, {mk['n']:,}경기)" if mk else "-"
        rows.append(f"| {SPORT_KO[sport]} | {what[sport]} | `{prim.name}` | {r['n_matches']:,} ({len(r['by_season'])}) | {_p(m['accuracy'])} | "
                    f"{_f(m['brier'])} | {_f(base['metrics']['brier']) if base else '-'} | {mk_txt} |")
    return "\n".join(rows) + "\n\nBrier는 결과 클래스 전체 합(낮을수록 좋음, 승패 종목은 0.5가 동전 던지기)."


def export(conn) -> list[str]:
    DOCS.mkdir(exist_ok=True)
    readme = DOCS.parent / "README.md"
    text = readme.read_text(encoding="utf-8")
    a, b = "<!-- results:start -->", "<!-- results:end -->"
    if a in text and b in text:
        text = text[:text.index(a) + len(a)] + "\n" + readme_summary(conn) + "\n" + text[text.index(b):]
        readme.write_text(text, encoding="utf-8")
    (DOCS / "backtest-report.md").write_text(backtest_report(conn), encoding="utf-8")
    (DOCS / "prediction-log.md").write_text(prediction_log(conn), encoding="utf-8")
    return ["README.md", "docs/backtest-report.md", "docs/prediction-log.md"]
