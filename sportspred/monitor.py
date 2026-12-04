"""운영 감시: 수집 실패·지연, 데이터 누락, 예측 누락, 채점 지연, 모델 성능 저하를 alert 표에 남긴다.

같은 문제는 확인(acknowledged)되기 전까지 한 번만 올라간다(dedupe_key). 알림 전달(메일·슬랙)은 notify()에서
환경 변수 ALERT_WEBHOOK_URL이 있으면 웹훅으로 보낸다.
"""
from __future__ import annotations

import json
import os

import requests

STALE_HOURS = {"football_data_uk": 48, "mlb_statsapi": 36, "espn_nba": 36, "kovo": 48}


def raise_alert(conn, kind: str, severity: str, message: str, detail: dict, dedupe_key: str) -> bool:
    row = conn.execute(
        """INSERT INTO alert (kind, severity, message, detail, dedupe_key) VALUES (%s, %s, %s, %s, %s)
           ON CONFLICT (dedupe_key) WHERE acknowledged_at IS NULL DO NOTHING RETURNING id""",
        (kind, severity, message, json.dumps(detail, ensure_ascii=False, default=str), dedupe_key),
    ).fetchone()
    if row:
        notify(severity, message)
    return row is not None


def notify(severity: str, message: str) -> None:
    url = os.environ.get("ALERT_WEBHOOK_URL")
    if not url:
        return
    try:
        requests.post(url, json={"text": f"[{severity}] {message}"}, timeout=10)
    except requests.RequestException:
        pass        # 알림 실패가 감시 자체를 멈추면 안 된다


def check_ingest(conn) -> int:
    n = 0
    for r in conn.execute(
            """SELECT id, provider, job, error, started_at FROM ingest_run
               WHERE status = 'failed' AND started_at > now() - interval '24 hours'"""):
        n += raise_alert(conn, "ingest_failed", "critical", f"수집 실패: {r['provider']} {r['job']}",
                         {"run_id": r["id"], "error": r["error"]}, f"ingest_failed:{r['provider']}:{r['job']}")
    for r in conn.execute(
            """SELECT provider, max(finished_at) FILTER (WHERE status IN ('ok', 'partial')) AS last_ok
               FROM ingest_run GROUP BY provider"""):
        hours = STALE_HOURS.get(r["provider"], 48)
        stale = conn.execute("SELECT %s::timestamptz < now() - make_interval(hours => %s) AS s", (r["last_ok"], hours)).fetchone()["s"]
        if r["last_ok"] is None or stale:
            n += raise_alert(conn, "ingest_stale", "warning", f"{r['provider']}: {hours}시간 넘게 성공한 수집 없음",
                             {"last_ok": r["last_ok"]}, f"ingest_stale:{r['provider']}")
    for r in conn.execute(
            """SELECT provider, count(*) AS n FROM ingest_run
               WHERE status = 'running' AND started_at < now() - interval '3 hours' GROUP BY provider"""):
        n += raise_alert(conn, "ingest_hung", "warning", f"{r['provider']}: 3시간 넘게 끝나지 않은 수집 {r['n']}건",
                         {}, f"ingest_hung:{r['provider']}")
    return n


def check_data(conn) -> int:
    n = 0
    for r in conn.execute(
            """SELECT kind, severity, count(*) AS n FROM data_issue WHERE resolved_at IS NULL
               GROUP BY kind, severity"""):
        n += raise_alert(conn, "data_issue", "warning" if r["severity"] != "info" else "info",
                         f"열린 데이터 문제: {r['kind']} {r['n']}건", {"count": r["n"]}, f"data_issue:{r['kind']}:{r['n'] // 10}")
    return n


def check_predictions(conn) -> int:
    n = 0
    # 예측 없이 시작한 경기(지난 2일, 대표 모델 기준)
    for r in conn.execute(
            """SELECT m.sport, count(*) AS n FROM match m
               WHERE m.kickoff_at BETWEEN now() - interval '2 days' AND now()
                 AND NOT EXISTS (SELECT 1 FROM prediction p WHERE p.match_id = m.id)
                 AND EXISTS (SELECT 1 FROM prediction p JOIN match m2 ON m2.id = p.match_id WHERE m2.sport = m.sport)
               GROUP BY m.sport"""):
        n += raise_alert(conn, "prediction_missing", "warning", f"{r['sport']}: 예측 없이 시작한 경기 {r['n']}건",
                         {"count": r["n"]}, f"prediction_missing:{r['sport']}:{r['n']}")
    # 끝났어야 하는데 채점 안 된 예측
    for r in conn.execute(
            """SELECT m.sport, count(*) AS n FROM prediction p JOIN match m ON m.id = p.match_id
               LEFT JOIN prediction_result pr ON pr.prediction_id = p.id
               WHERE pr.prediction_id IS NULL AND m.status NOT IN ('postponed', 'cancelled')
                 AND m.kickoff_at < now() - interval '2 days' GROUP BY m.sport"""):
        n += raise_alert(conn, "settle_delayed", "warning", f"{r['sport']}: 경기 2일 뒤에도 채점 안 된 예측 {r['n']}건",
                         {"count": r["n"]}, f"settle_delayed:{r['sport']}")
    return n


def check_drift(conn, window: int = 100, tolerance: float = 0.03) -> int:
    """최근 채점 window건의 Brier가 같은 모델 백테스트 Brier보다 tolerance 넘게 나쁘면 경고."""
    n = 0
    for r in conn.execute(
            """WITH recent AS (
                 SELECT p.model_id, pr.brier, row_number() OVER (PARTITION BY p.model_id ORDER BY m.kickoff_at DESC) AS k
                 FROM prediction p JOIN prediction_result pr ON pr.prediction_id = p.id JOIN match m ON m.id = p.match_id)
               SELECT mo.id, mo.sport, mo.name, mo.version, avg(r.brier) AS live, count(*) AS n,
                      (SELECT (b.metrics->>'brier')::float FROM backtest_run b WHERE b.model_id = mo.id ORDER BY b.id DESC LIMIT 1) AS bt
               FROM recent r JOIN model mo ON mo.id = r.model_id WHERE r.k <= %s
               GROUP BY mo.id""", (window,)):
        if r["bt"] is not None and r["n"] >= window and r["live"] > r["bt"] + tolerance:
            n += raise_alert(conn, "model_drift", "warning",
                             f"{r['sport']} {r['name']} v{r['version']}: 최근 {r['n']}경기 Brier {r['live']:.3f} (백테스트 {r['bt']:.3f})",
                             {"live": r["live"], "backtest": r["bt"]}, f"model_drift:{r['id']}")
    return n


def run_all(conn) -> dict:
    out = {"ingest": check_ingest(conn), "data": check_data(conn), "predictions": check_predictions(conn), "drift": check_drift(conn)}
    conn.commit()
    return out
