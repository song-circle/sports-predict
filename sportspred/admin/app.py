"""관리자 화면(FastAPI + 서버 렌더링). 실행: python -m sportspred admin  → http://127.0.0.1:8000

로그인은 HTTP Basic(ADMIN_USER / ADMIN_PASSWORD). 화면은 읽기 위주이고, 바꾸는 동작은
회원 정지·복구, 결제 환불 표시, 알림 확인, 데이터 문제 해결 처리, 리포트 생성뿐이다.
"""
from __future__ import annotations

import json
import secrets
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from sportspred import config, db

HERE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(HERE / "templates"))
security = HTTPBasic()
SPORT_KO = {"football": "축구", "basketball": "농구", "baseball": "야구", "volleyball": "배구"}
templates.env.globals["SPORT_KO"] = SPORT_KO
templates.env.filters["pct"] = lambda v, d=1: "-" if v is None else f"{float(v) * 100:.{d}f}%"
templates.env.filters["num"] = lambda v, d=3: "-" if v is None else f"{float(v):.{d}f}"
templates.env.filters["won"] = lambda v: "-" if v is None else f"{int(v):,}원"
templates.env.filters["dt"] = lambda v: "-" if v is None else v.astimezone().strftime("%Y-%m-%d %H:%M")
templates.env.filters["ordered"] = lambda probs: [(k, probs[k]) for k in ("home", "draw", "away") if k in (probs or {})]
templates.env.filters["tojson_pretty"] = lambda v: json.dumps(v, ensure_ascii=False, indent=1, default=str)


def admin(cred: HTTPBasicCredentials = Depends(security)) -> str:
    user, pw = config.get("ADMIN_USER", "admin"), config.get("ADMIN_PASSWORD")
    if not pw or not (secrets.compare_digest(cred.username, user) and secrets.compare_digest(cred.password, pw)):
        raise HTTPException(401, "로그인 필요", headers={"WWW-Authenticate": "Basic"})
    return cred.username


app = FastAPI(title="sportspred 관리자", dependencies=[Depends(admin)])


def q(sql: str, params=()) -> list[dict]:
    with db.session() as conn:
        return conn.execute(sql, params).fetchall()


def one(sql: str, params=()) -> dict:
    rows = q(sql, params)
    return rows[0] if rows else {}


def page(request: Request, name: str, **ctx) -> HTMLResponse:
    return templates.TemplateResponse(request, name, {"active": name.split(".")[0], **ctx})


# ------------------------------------------------------------------ 대시보드

@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    svc = one("""SELECT (SELECT count(*) FROM member) AS members,
                        (SELECT count(*) FROM member WHERE created_at > now() - interval '30 days') AS new30,
                        (SELECT count(*) FROM subscription WHERE status = 'active') AS active_subs,
                        (SELECT coalesce(sum(p.price_krw), 0) FROM subscription s JOIN plan p ON p.code = s.plan_code
                          WHERE s.status = 'active') AS mrr,
                        (SELECT coalesce(sum(amount) FILTER (WHERE status = 'paid'), 0) FROM payment
                          WHERE created_at > now() - interval '30 days') AS revenue30,
                        (SELECT count(*) FROM payment WHERE status = 'failed' AND created_at > now() - interval '30 days') AS failed30,
                        (SELECT count(*) FROM usage_event WHERE created_at > now() - interval '1 day') AS usage24""")
    alerts = q("""SELECT severity, count(*) AS n FROM alert WHERE acknowledged_at IS NULL GROUP BY severity""")
    providers = provider_status()
    data = q("""SELECT m.sport, count(*) AS matches, count(*) FILTER (WHERE m.status = 'finished') AS finished,
                       count(*) FILTER (WHERE m.status = 'scheduled' AND m.kickoff_at > now()) AS upcoming,
                       min(m.kickoff_at) AS first, max(m.kickoff_at) FILTER (WHERE m.status = 'finished') AS last_result
                FROM match m GROUP BY m.sport ORDER BY m.sport""")
    live = live_summary(30)
    return page(request, "dashboard.html", svc=svc, alerts={a["severity"]: a["n"] for a in alerts},
                providers=providers, data=data, live=live)


def provider_status() -> list[dict]:
    return q("""SELECT p.code, p.name, p.licence_note,
                       (SELECT status FROM ingest_run r WHERE r.provider = p.code ORDER BY id DESC LIMIT 1) AS last_status,
                       (SELECT max(finished_at) FROM ingest_run r WHERE r.provider = p.code AND status IN ('ok','partial')) AS last_ok,
                       (SELECT count(*) FROM ingest_run r WHERE r.provider = p.code AND started_at > now() - interval '7 days') AS runs7,
                       (SELECT count(*) FROM ingest_run r WHERE r.provider = p.code AND status = 'failed'
                          AND started_at > now() - interval '7 days') AS failed7,
                       (SELECT avg(extract(epoch FROM finished_at - started_at)) FROM ingest_run r
                          WHERE r.provider = p.code AND finished_at IS NOT NULL AND started_at > now() - interval '7 days') AS avg_sec,
                       (SELECT error FROM ingest_run r WHERE r.provider = p.code AND status = 'failed' ORDER BY id DESC LIMIT 1) AS last_error
                FROM provider p ORDER BY p.code""")


def live_summary(days: int) -> list[dict]:
    return q("""SELECT sport, model, version, count(*) AS n, avg(correct::int) AS acc, avg(brier) AS brier, avg(log_loss) AS log_loss
                FROM prediction_vs_result WHERE settled_at IS NOT NULL AND kickoff_at > now() - make_interval(days => %s)
                GROUP BY sport, model, version ORDER BY sport""", (days,))


# ------------------------------------------------------------------ 회원·구독·결제·이용

@app.get("/members", response_class=HTMLResponse)
def members(request: Request, q_: str = Query("", alias="q"), status: str = "", plan: str = ""):
    rows = q("""SELECT m.*, s.plan_code, s.status AS sub_status, s.ends_at,
                       (SELECT count(*) FROM usage_event u WHERE u.member_id = m.id AND u.created_at > now() - interval '30 days') AS usage30
                FROM member m
                LEFT JOIN LATERAL (SELECT * FROM subscription s WHERE s.member_id = m.id ORDER BY started_at DESC LIMIT 1) s ON true
                WHERE (%(q)s = '' OR m.email ILIKE '%%' || %(q)s || '%%' OR m.name ILIKE '%%' || %(q)s || '%%')
                  AND (%(st)s = '' OR m.status = %(st)s) AND (%(pl)s = '' OR s.plan_code = %(pl)s)
                ORDER BY m.created_at DESC LIMIT 300""", {"q": q_, "st": status, "pl": plan})
    plans = q("SELECT * FROM plan ORDER BY price_krw")
    return page(request, "members.html", rows=rows, q_=q_, status=status, plan=plan, plans=plans)


@app.get("/members/{mid}", response_class=HTMLResponse)
def member_detail(request: Request, mid: int):
    m = one("SELECT * FROM member WHERE id = %s", (mid,))
    if not m:
        raise HTTPException(404)
    subs = q("SELECT s.*, p.name AS plan_name, p.price_krw FROM subscription s JOIN plan p ON p.code = s.plan_code WHERE member_id = %s ORDER BY started_at DESC", (mid,))
    pays = q("SELECT * FROM payment WHERE member_id = %s ORDER BY created_at DESC", (mid,))
    usage = q("""SELECT kind, count(*) AS n, max(created_at) AS last FROM usage_event WHERE member_id = %s GROUP BY kind ORDER BY n DESC""", (mid,))
    return page(request, "member_detail.html", m=m, subs=subs, pays=pays, usage=usage)


@app.post("/members/{mid}/status")
def member_status(mid: int, status: str = Form(...)):
    if status not in ("active", "suspended"):
        raise HTTPException(400)
    with db.session() as conn:
        conn.execute("UPDATE member SET status = %s WHERE id = %s", (status, mid))
    return RedirectResponse(f"/members/{mid}", status_code=303)


@app.get("/subscriptions", response_class=HTMLResponse)
def subscriptions(request: Request, status: str = "active"):
    by_plan = q("""SELECT p.code, p.name, p.price_krw, count(s.id) FILTER (WHERE s.status = 'active') AS active,
                          count(s.id) FILTER (WHERE s.status = 'cancelled') AS cancelled,
                          count(s.id) FILTER (WHERE s.status = 'past_due') AS past_due,
                          count(s.id) FILTER (WHERE s.status = 'expired') AS expired
                   FROM plan p LEFT JOIN subscription s ON s.plan_code = p.code GROUP BY p.code ORDER BY p.price_krw""")
    rows = q("""SELECT s.*, m.email, m.name FROM subscription s JOIN member m ON m.id = s.member_id
                WHERE (%s = '' OR s.status = %s) ORDER BY s.started_at DESC LIMIT 300""", (status, status))
    return page(request, "subscriptions.html", by_plan=by_plan, rows=rows, status=status)


@app.get("/payments", response_class=HTMLResponse)
def payments(request: Request, status: str = ""):
    monthly = q("""SELECT to_char(date_trunc('month', created_at), 'YYYY-MM') AS month,
                          sum(amount) FILTER (WHERE status = 'paid') AS paid, sum(amount) FILTER (WHERE status = 'refunded') AS refunded,
                          count(*) FILTER (WHERE status = 'failed') AS failed, count(*) AS n
                   FROM payment GROUP BY 1 ORDER BY 1 DESC LIMIT 12""")
    rows = q("""SELECT p.*, m.email FROM payment p JOIN member m ON m.id = p.member_id
                WHERE (%s = '' OR p.status = %s) ORDER BY p.created_at DESC LIMIT 300""", (status, status))
    return page(request, "payments.html", monthly=monthly, rows=rows, status=status)


@app.post("/payments/{pid}/refund")
def refund(pid: int):
    with db.session() as conn:
        conn.execute("UPDATE payment SET status = 'refunded' WHERE id = %s AND status = 'paid'", (pid,))
    return RedirectResponse("/payments", status_code=303)


@app.get("/usage", response_class=HTMLResponse)
def usage(request: Request):
    daily = q("""SELECT to_char(created_at::date, 'MM-DD') AS day, count(*) FILTER (WHERE kind = 'view_prediction') AS pred,
                        count(*) FILTER (WHERE kind = 'view_report') AS report, count(*) FILTER (WHERE kind = 'login') AS login,
                        count(*) FILTER (WHERE kind = 'api_call') AS api, count(DISTINCT member_id) AS users
                 FROM usage_event WHERE created_at > now() - interval '30 days' GROUP BY created_at::date ORDER BY created_at::date DESC""")
    top = q("""SELECT m.id, m.email, m.name, count(*) AS n FROM usage_event u JOIN member m ON m.id = u.member_id
               WHERE u.created_at > now() - interval '30 days' GROUP BY m.id ORDER BY n DESC LIMIT 20""")
    return page(request, "usage.html", daily=daily, top=top)


# ------------------------------------------------------------------ 수집·API 상태·데이터 문제

@app.get("/collection", response_class=HTMLResponse)
def collection(request: Request, provider: str = "", status: str = ""):
    runs = q("""SELECT *, extract(epoch FROM finished_at - started_at) AS sec FROM ingest_run
                WHERE (%(p)s = '' OR provider = %(p)s) AND (%(s)s = '' OR status = %(s)s) ORDER BY id DESC LIMIT 200""",
             {"p": provider, "s": status})
    issues = q("""SELECT d.*, l.code AS league FROM data_issue d LEFT JOIN match m ON m.id = d.match_id
                  LEFT JOIN league l ON l.id = m.league_id WHERE d.resolved_at IS NULL ORDER BY d.id DESC LIMIT 200""")
    issue_counts = q("""SELECT kind, severity, count(*) FILTER (WHERE resolved_at IS NULL) AS open, count(*) AS total
                        FROM data_issue GROUP BY kind, severity ORDER BY open DESC""")
    return page(request, "collection.html", providers=provider_status(), runs=runs, issues=issues, issue_counts=issue_counts,
                provider=provider, status=status)


@app.post("/issues/{iid}/resolve")
def resolve_issue(iid: int):
    with db.session() as conn:
        conn.execute("UPDATE data_issue SET resolved_at = now() WHERE id = %s", (iid,))
    return RedirectResponse("/collection", status_code=303)


# ------------------------------------------------------------------ 모델·백테스트

@app.get("/models", response_class=HTMLResponse)
def models(request: Request, sport: str = "football"):
    runs = q("""SELECT b.id, mo.name, mo.version, mo.algorithm, b.scope, b.test_from, b.test_to, b.n_matches, b.metrics, b.baselines,
                       b.created_at, b.git_commit
                FROM backtest_run b JOIN model mo ON mo.id = b.model_id WHERE mo.sport = %s ORDER BY b.id DESC""", (sport,))
    latest = {}
    for r in runs:
        latest.setdefault((r["name"], r["version"]), r)
    return page(request, "models.html", sport=sport, runs=runs, latest=sorted(latest.values(), key=lambda r: r["metrics"]["brier"]))


@app.get("/models/run/{rid}", response_class=HTMLResponse)
def backtest_detail(request: Request, rid: int):
    r = one("""SELECT b.*, mo.name, mo.version, mo.sport, mo.algorithm, mo.features, mo.params FROM backtest_run b
               JOIN model mo ON mo.id = b.model_id WHERE b.id = %s""", (rid,))
    if not r:
        raise HTTPException(404)
    return page(request, "backtest_detail.html", r=r)


# ------------------------------------------------------------------ 예측·리포트·결과

@app.get("/predictions", response_class=HTMLResponse)
def predictions(request: Request, sport: str = ""):
    rows = q("""SELECT v.*, (SELECT string_agg(r.lang || ':' || r.status, ' ' ORDER BY r.lang) FROM report r
                            WHERE r.prediction_id = v.prediction_id) AS reports
                FROM prediction_vs_result v WHERE v.kickoff_at > now() - interval '1 day' AND (%s = '' OR v.sport = %s)
                ORDER BY v.kickoff_at LIMIT 300""", (sport, sport))
    return page(request, "predictions.html", rows=rows, sport=sport)


@app.get("/predictions/{pid}", response_class=HTMLResponse)
def prediction_detail(request: Request, pid: int):
    p = one("""SELECT v.*, p.features, p.features_as_of FROM prediction_vs_result v JOIN prediction p ON p.id = v.prediction_id
               WHERE v.prediction_id = %s""", (pid,))
    if not p:
        raise HTTPException(404)
    reports = q("SELECT * FROM report WHERE prediction_id = %s ORDER BY lang, id DESC", (pid,))
    return page(request, "prediction_detail.html", p=p, reports=reports)


@app.post("/predictions/{pid}/report")
def make_reports(pid: int):
    from sportspred import report

    with db.session() as conn:
        r = conn.execute("SELECT p.id, m.sport, p.probs, p.features FROM prediction p JOIN match m ON m.id = p.match_id WHERE p.id = %s",
                         (pid,)).fetchone()
        client = report.default_client()
        for lang in report.LANGS:
            rep = report.make_report(r["sport"], r["probs"], r["features"], lang, client)
            conn.execute(
                """INSERT INTO report (prediction_id, lang, generator, facts, draft, rendered, validation, status)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (prediction_id, lang, generator) DO NOTHING""",
                (pid, lang, rep.generator, json.dumps(rep.facts, ensure_ascii=False), json.dumps(rep.draft, ensure_ascii=False),
                 rep.rendered, json.dumps(rep.validation, ensure_ascii=False), rep.status))
    return RedirectResponse(f"/predictions/{pid}", status_code=303)


@app.get("/reports", response_class=HTMLResponse)
def reports(request: Request, lang: str = "", status: str = ""):
    rows = q("""SELECT r.id, r.prediction_id, r.lang, r.generator, r.status, r.validation, r.created_at, v.sport, v.home, v.away, v.kickoff_at
                FROM report r JOIN prediction_vs_result v ON v.prediction_id = r.prediction_id
                WHERE (%(l)s = '' OR r.lang = %(l)s) AND (%(s)s = '' OR r.status = %(s)s) ORDER BY r.id DESC LIMIT 300""",
             {"l": lang, "s": status})
    counts = q("SELECT lang, status, generator, count(*) AS n FROM report GROUP BY 1, 2, 3 ORDER BY 1, 2")
    return page(request, "reports.html", rows=rows, counts=counts, lang=lang, status=status)


@app.get("/results", response_class=HTMLResponse)
def results(request: Request, sport: str = "", days: int = 90):
    rows = q("""SELECT * FROM prediction_vs_result WHERE settled_at IS NOT NULL AND (%s = '' OR sport = %s)
                ORDER BY kickoff_at DESC LIMIT 300""", (sport, sport))
    weekly = q("""SELECT sport, to_char(date_trunc('week', kickoff_at), 'YYYY-MM-DD') AS week, count(*) AS n,
                         avg(correct::int) AS acc, avg(brier) AS brier
                  FROM prediction_vs_result WHERE settled_at IS NOT NULL GROUP BY 1, 2 ORDER BY 2 DESC, 1 LIMIT 60""")
    return page(request, "results.html", rows=rows, summary=live_summary(days), weekly=weekly, sport=sport, days=days)


# ------------------------------------------------------------------ 알림·통계

@app.get("/alerts", response_class=HTMLResponse)
def alerts(request: Request, show: str = "open"):
    rows = q("""SELECT * FROM alert WHERE (%s = 'all' OR acknowledged_at IS NULL) ORDER BY
                CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, id DESC LIMIT 300""", (show,))
    return page(request, "alerts.html", rows=rows, show=show)


@app.post("/alerts/{aid}/ack")
def ack(aid: int):
    with db.session() as conn:
        conn.execute("UPDATE alert SET acknowledged_at = now() WHERE id = %s AND acknowledged_at IS NULL", (aid,))
    return RedirectResponse("/alerts", status_code=303)


@app.get("/stats", response_class=HTMLResponse)
def stats(request: Request):
    monthly = q("""WITH months AS (SELECT generate_series(date_trunc('month', now()) - interval '5 months', date_trunc('month', now()),
                                                         interval '1 month') AS m)
                   SELECT to_char(m, 'YYYY-MM') AS month,
                          (SELECT count(*) FROM member WHERE date_trunc('month', created_at) = m) AS signups,
                          (SELECT count(*) FROM subscription WHERE date_trunc('month', started_at) = m) AS new_subs,
                          (SELECT count(*) FROM subscription WHERE date_trunc('month', cancelled_at) = m) AS cancels,
                          (SELECT coalesce(sum(amount), 0) FROM payment WHERE status = 'paid' AND date_trunc('month', created_at) = m) AS revenue,
                          (SELECT count(*) FROM prediction WHERE date_trunc('month', created_at) = m) AS predictions,
                          (SELECT count(*) FROM report WHERE date_trunc('month', created_at) = m) AS reports
                   FROM months ORDER BY m DESC""")
    locales = q("SELECT locale, count(*) AS n FROM member GROUP BY locale ORDER BY n DESC")
    per_sport = q("""SELECT m.sport, count(p.id) AS predictions, count(r.prediction_id) AS settled FROM prediction p
                     JOIN match m ON m.id = p.match_id LEFT JOIN prediction_result r ON r.prediction_id = p.id GROUP BY m.sport""")
    return page(request, "stats.html", monthly=monthly, locales=locales, per_sport=per_sport)
