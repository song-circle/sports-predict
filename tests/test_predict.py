"""실전 예측 장부: 경기 전에만 저장, 수정·삭제 불가, 끝나면 채점, 감시 알림."""
import random
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from sportspred import monitor, predict
from sportspred.ingest import kovo
from sportspred.ingest.base import IngestRun, MatchRecord, ensure_provider

TEAMS = [("1001", "A"), ("1002", "B"), ("1003", "C"), ("1004", "D")]


def rec(i, when, finished, rng):
    (hc, hn), (ac, an) = rng.sample(TEAMS, 2)
    hs = rng.choice([3, 3, 3, 0, 1, 2]) if finished else None
    as_ = (3 if hs < 3 else rng.choice([0, 1, 2])) if finished else None
    return MatchRecord(sport="volleyball", league_code="KOVO-M", league_name="M", country="KOR",
                       season=f"{when.year}-{str(when.year + 1)[2:]}", external_id=str(i), kickoff_at=when,
                       match_date=when.date(), home_external_id=hc, home_name=hn, away_external_id=ac, away_name=an,
                       status="finished" if finished else "scheduled", home_score=hs, away_score=as_)


@pytest.fixture()
def ledger(conn):
    rng = random.Random(1)
    now = datetime.now(timezone.utc)
    ensure_provider(conn, kovo.PROVIDER, kovo.PROVIDER_NAME, kovo.LICENCE)
    with IngestRun(conn, kovo.PROVIDER, "t") as run:
        for i in range(600):                         # 두 시즌치 끝난 경기
            run.save(rec(i, now - timedelta(days=700 - i), True, rng))
        for i in range(600, 606):                    # 앞으로 6일 안 예정 경기(하루 하나)
            run.save(rec(i, now + timedelta(hours=6 + 24 * (i - 600)), False, rng))
    return conn


def test_predict_once_immutable_then_settle(ledger):
    conn = ledger
    res = predict.predict(conn, "volleyball", days=7)
    assert res["inserted"] == 6
    assert predict.predict(conn, "volleyball", days=7)["inserted"] == 0          # 같은 경기는 다시 예측하지 않는다
    pid = conn.execute("SELECT id FROM prediction ORDER BY id LIMIT 1").fetchone()["id"]
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("UPDATE prediction SET probs = '{}' WHERE id = %s", (pid,))
    conn.rollback()
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("DELETE FROM prediction WHERE id = %s", (pid,))
    conn.rollback()
    # 경기 시작 뒤에는 넣을 수 없다
    mid = conn.execute("SELECT id FROM match WHERE status = 'finished' LIMIT 1").fetchone()["id"]
    model_id = conn.execute("SELECT model_id FROM prediction LIMIT 1").fetchone()["model_id"]
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("INSERT INTO prediction (model_id, match_id, probs, features, features_as_of) VALUES (%s, %s, '{}', '{}', now())",
                     (model_id, mid))
    conn.rollback()
    # 결과가 들어오면 채점
    m = conn.execute("SELECT match_id, probs FROM prediction WHERE id = %s", (pid,)).fetchone()
    conn.execute("UPDATE match SET status = 'finished', home_score = 3, away_score = 1, result = 'home' WHERE id = %s", (m["match_id"],))
    assert predict.settle(conn) == 1
    r = conn.execute("SELECT * FROM prediction_result WHERE prediction_id = %s", (pid,)).fetchone()
    p = m["probs"]
    assert r["correct"] == (p["home"] > p["away"])
    assert r["brier"] == pytest.approx((p["home"] - 1) ** 2 + p["away"] ** 2)
    assert predict.settle(conn) == 0


def test_monitor_raises_each_alert_once(ledger):
    conn = ledger
    conn.execute("INSERT INTO ingest_run (provider, job, status, error) VALUES ('kovo', 'x', 'failed', 'boom')")
    first = monitor.run_all(conn)
    assert first["ingest"] >= 1
    assert monitor.run_all(conn)["ingest"] == 0                                 # 확인 전까지 다시 올리지 않는다
    a = conn.execute("SELECT * FROM alert WHERE kind = 'ingest_failed'").fetchone()
    assert a["severity"] == "critical"
    conn.execute("UPDATE alert SET acknowledged_at = now() WHERE id = %s", (a["id"],))
    assert monitor.run_all(conn)["ingest"] >= 1                                 # 확인한 뒤 같은 문제가 남아 있으면 다시
