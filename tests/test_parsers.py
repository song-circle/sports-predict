"""농구(ESPN)·배구(KOVO)·야구(MLB) 응답 → 표준 레코드, 팀 이름 변경 처리."""
from datetime import date

from sportspred.ingest import kovo, mlb, nba_espn
from sportspred.ingest.base import IngestRun, ensure_provider, validate


def kovo_game(gnum=1, gdate="2025-10-18", hname="흥국생명 핑크스파이더스", hs=3, as_=1):
    g = {"seasonCode": "022", "leagueCode": "201", "gender": "2", "gnum": gnum, "hcode": "2004", "hname": hname,
         "acode": "2003", "aname": "정관장 레드스파크스", "gdate": gdate, "gstime": "16:00", "hspoint": hs, "aspoint": as_}
    for i, (h, a) in enumerate([(26, 24), (25, 16), (18, 25), (25, 19), (0, 0)], 1):
        g[f"hs{i}point"], g[f"as{i}point"] = h, a
    return g


def test_kovo_parse_sets_stats_players():
    detail = {"team": [{"tcode": "2004", "att": 143, "ats": 52, "ate": 4, "atf": 12, "bs": 8, "rt": 73, "rs": 32},
                       {"tcode": "2003", "att": 145, "ats": 53, "ate": 16, "atf": 8, "bs": 12, "rt": 80, "rs": 22}],
              "player": [{"tcode": "2004", "pcode": "1000149", "pname": "REBECCA  LATHAM", "ynS1": "-1", "ynS2": "-1",
                          "ynS3": "-1", "ynS4": "-1", "ynS5": "-2", "point": 28, "att": 53, "ats": 26, "position": "OP"}]}
    r = kovo.parse_game(kovo_game(), detail, 2025)
    validate(r)
    assert (r.league_code, r.season, r.status, r.home_score, r.away_score) == ("KOVO-W", "2025-26", "finished", 3, 1)
    assert r.kickoff_at.isoformat() == "2025-10-18T16:00:00+09:00"
    assert r.team_stats["home"]["sets"] == [26, 25, 18, 25] and r.team_stats["home"]["attack_kill"] == 52
    p = r.players[0]
    assert p.name == "REBECCA  LATHAM".strip() and p.minutes == 4.0 and p.started and p.stats["pts"] == 28
    future = kovo.parse_game(kovo_game(hs=0, as_=0), None, 2025)
    assert future.status == "scheduled" and future.home_score is None
    assert kovo.season_code(2025) == "022" and kovo.season_code(2015) == "012"


def test_nba_parse_box_absences_odds():
    ev = {"id": "401810164", "date": "2025-12-02T00:00Z", "season": {"year": 2026, "type": 2},
          "status": {"type": {"name": "STATUS_FINAL", "state": "post", "completed": True}},
          "competitions": [{"competitors": [
              {"homeAway": "home", "score": "99", "team": {"id": "8", "displayName": "Detroit Pistons"}},
              {"homeAway": "away", "score": "98", "team": {"id": "1", "displayName": "Atlanta Hawks"}}]}]}
    summary = {"boxscore": {"teams": [{"team": {"id": "8"}, "statistics": [
        {"name": "fieldGoalsMade-fieldGoalsAttempted", "displayValue": "38-86"}, {"name": "offensiveRebounds", "displayValue": "18"},
        {"name": "totalTurnovers", "displayValue": "23"}]}],
        "players": [{"team": {"id": "8"}, "statistics": [{"keys": ["minutes", "points", "plusMinus"], "athletes": [
            {"athlete": {"id": "10", "displayName": "A"}, "starter": True, "stats": ["36", "20", "+3"]},
            {"athlete": {"id": "11", "displayName": "B"}, "didNotPlay": True, "reason": "ILLNESS", "stats": []}]}]}]},
        "pickcenter": [{"provider": {"name": "Draft Kings"}, "homeTeamOdds": {"moneyLine": -410}, "awayTeamOdds": {"moneyLine": 320}}]}
    r = nba_espn.parse_event(ev, summary)
    validate(r)
    assert (r.season, r.match_date, r.home_score, r.away_score) == ("2025-26", date(2025, 12, 1), 99, 98)   # 미국 동부 날짜
    assert r.team_stats["home"] == {"fgm": 38, "fga": 86, "orb": 18, "tov": 23}
    assert [(p.external_id, p.minutes, p.started) for p in r.players] == [("espn:10", 36.0, True), ("espn:11", 0.0, False)]
    assert r.players[1].stats == {"dnp": "ILLNESS"}
    assert ("espn_draftkings", "ml", "home", "pre", round(1 + 100 / 410, 4)) in r.odds
    assert ("espn_draftkings", "ml", "away", "pre", 4.2) in r.odds


def test_mlb_starter_is_first_pitcher():
    g = {"gamePk": 1, "gameDate": "2024-04-01T23:05:00Z", "officialDate": "2024-04-01", "season": "2024", "gameNumber": 2,
         "status": {"abstractGameState": "Final", "detailedState": "Final"},
         "teams": {"home": {"team": {"id": 147, "name": "New York Yankees"}, "score": 5,
                            "probablePitcher": {"id": 99, "fullName": "Starter H"}},
                   "away": {"team": {"id": 111, "name": "Boston Red Sox"}, "score": 3}}}
    side = lambda tid, pids: {"team": {"id": tid}, "teamStats": {"batting": {"runs": 5, "hits": 9}, "pitching": {"outs": 27}},  # noqa: E731
                              "pitchers": pids, "players": {f"ID{p}": {"person": {"fullName": f"P{p}"},
                                                                    "stats": {"pitching": {"outs": 18 if p in (99, 5) else 9, "strikeOuts": 4}}} for p in pids}}
    box = {"teams": {"home": side(147, [99, 7]), "away": side(111, [5, 6])}}
    r = mlb.parse_game(g, box)
    validate(r)
    assert r.game_number == 2 and r.team_stats["home"]["probable_pitcher"]["id"] == "mlb:99"
    starters = [(p.external_id, p.stats["role"], p.minutes) for p in r.players if p.started]
    assert starters == [("mlb:99", "SP", 6.0), ("mlb:5", "SP", 6.0)]


def test_team_display_name_follows_latest_season(conn):
    ensure_provider(conn, kovo.PROVIDER, kovo.PROVIDER_NAME, kovo.LICENCE)
    with IngestRun(conn, kovo.PROVIDER, "t") as run:
        run.save(kovo.parse_game(kovo_game(1, "2025-10-18", "흥국생명 핑크스파이더스"), None, 2025))
        run.save(kovo.parse_game(kovo_game(2, "2025-11-01", "흥국생명 새 이름"), None, 2025))
        run.save(kovo.parse_game(kovo_game(3, "2025-10-20", "흥국생명 옛 이름"), None, 2025))   # 더 오래된 경기는 이름을 안 바꾼다
    names = {r["name"] for r in conn.execute("SELECT t.name FROM team t JOIN team_alias a ON a.team_id = t.id WHERE a.external_id = '2004'")}
    assert names == {"흥국생명 새 이름"}
    assert conn.execute("SELECT count(*) AS n FROM team WHERE sport = 'volleyball'").fetchone()["n"] == 2


def test_nba_undecided_matchup_is_skipped_and_same_name_rejected():
    import pytest
    from sportspred.ingest.base import Rejected
    ev = {"id": "1", "date": "2026-12-08T05:00Z", "season": {"year": 2027, "type": 2},
          "status": {"type": {"name": "STATUS_SCHEDULED", "state": "pre", "completed": False}},
          "competitions": [{"competitors": [{"homeAway": "home", "team": {"id": "-1", "displayName": "TBD"}},
                                            {"homeAway": "away", "team": {"id": "-2", "displayName": "TBD"}}]}]}
    assert nba_espn.undecided(ev)
    with pytest.raises(Rejected):
        validate(nba_espn.parse_event(ev, None))


def test_finished_match_is_not_reverted_by_stale_schedule(conn):
    ensure_provider(conn, kovo.PROVIDER, kovo.PROVIDER_NAME, kovo.LICENCE)
    with IngestRun(conn, kovo.PROVIDER, "t") as run:
        run.save(kovo.parse_game(kovo_game(), None, 2025))                      # 끝난 경기
        run.save(kovo.parse_game(kovo_game(hs=0, as_=0), None, 2025))           # 같은 경기, 늦게 갱신된 '예정' 자료
    m = conn.execute("SELECT status, home_score FROM match").fetchone()
    assert m == {"status": "finished", "home_score": 3}
    assert conn.execute("SELECT kind FROM data_issue").fetchone()["kind"] == "status_regression"
