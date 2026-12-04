from datetime import timedelta
from pathlib import Path

import pytest

from sportspred.ingest import football_uk as fu
from sportspred.ingest.base import IngestRun, ensure_provider, Rejected, validate

FIX = Path(__file__).parent / "fixtures"


def records():
    return list(fu.parse_csv((FIX / "e0_sample.csv").read_text(encoding="utf-8"), "2324"))


def test_parse_first_row():
    r = records()[0]
    assert (r.home_name, r.away_name, r.home_score, r.away_score) == ("Burnley", "Man City", 0, 3)
    assert r.result() == "away" and r.season == "2023-24" and r.status == "finished"
    assert r.kickoff_at.isoformat() == "2023-08-11T20:00:00+01:00"   # 영국 여름 시간
    assert r.team_stats["home"]["shots"] == 6 and r.team_stats["away"]["shots_on_target"] == 8
    assert ("market_avg", "1x2", "home", "pre", 9.02) in r.odds
    assert {kind for _, _, _, kind, _ in r.odds} == {"pre", "close"}


def save(conn, recs):
    ensure_provider(conn, fu.PROVIDER, fu.PROVIDER_NAME, fu.LICENCE)
    with IngestRun(conn, fu.PROVIDER, "test") as run:
        run.save_all(recs)
    return run


def test_ingest_is_idempotent(conn):
    first = save(conn, records())
    assert first.counts["inserted"] == 5
    second = save(conn, records())
    assert second.counts == {"fetched": 5, "inserted": 0, "updated": 0, "unchanged": 5, "rejected": 0}
    assert conn.execute("SELECT count(*) AS c FROM match").fetchone()["c"] == 5
    run = conn.execute("SELECT status, inserted FROM ingest_run WHERE id = %s", (first.id,)).fetchone()
    assert run == {"status": "ok", "inserted": 5}


def test_fixture_then_result_is_same_match(conn):
    rec = records()[0]
    sched = fu.MatchRecord(**{**rec.__dict__, "status": "scheduled", "home_score": None, "away_score": None, "team_stats": {}, "odds": []})
    save(conn, [sched])
    run = save(conn, [rec])
    assert run.counts["updated"] == 1
    m = conn.execute("SELECT status, result FROM match").fetchall()
    assert m == [{"status": "finished", "result": "away"}]


def test_other_provider_same_match_dedupes(conn):
    rec = records()[0]
    save(conn, [rec])
    # 다른 ID로 같은 경기가 들어와도(같은 리그·날짜·홈·원정) 한 경기
    again = fu.MatchRecord(**{**rec.__dict__, "external_id": "other-id-1"})
    run = save(conn, [again])
    assert run.counts["updated"] == 1
    assert conn.execute("SELECT count(*) AS c FROM match").fetchone()["c"] == 1
    assert conn.execute("SELECT count(*) AS c FROM match_source").fetchone()["c"] == 2


def test_rejects_bad_records(conn):
    rec = records()[0]
    bad = fu.MatchRecord(**{**rec.__dict__, "away_external_id": rec.home_external_id})
    run = save(conn, [bad])
    assert run.counts["rejected"] == 1
    assert conn.execute("SELECT status FROM ingest_run").fetchone()["status"] == "partial"
    assert conn.execute("SELECT kind FROM data_issue").fetchone()["kind"] == "rejected"


@pytest.mark.parametrize("sport,h,a", [("basketball", 100, 100), ("volleyball", 3, 2), ("volleyball", 2, 1)])
def test_sport_rules(sport, h, a):
    rec = records()[0]
    r = fu.MatchRecord(**{**rec.__dict__, "sport": sport, "home_score": h, "away_score": a})
    if sport == "volleyball" and (h, a) == (3, 2):
        validate(r)
    else:
        with pytest.raises(Rejected):
            validate(r)


def test_failed_run_is_recorded(conn):
    ensure_provider(conn, fu.PROVIDER, fu.PROVIDER_NAME, fu.LICENCE)
    with pytest.raises(RuntimeError):
        with IngestRun(conn, fu.PROVIDER, "boom"):
            raise RuntimeError("provider down")
    r = conn.execute("SELECT status, error FROM ingest_run").fetchone()
    assert r["status"] == "failed" and "provider down" in r["error"]
