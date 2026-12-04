"""정합성 검사. 수집 뒤에 돌려 문제를 data_issue에 남긴다(같은 문제가 열려 있으면 다시 넣지 않음)."""
from __future__ import annotations

import json

import psycopg


def _open_issue(conn, kind: str, severity: str, detail: dict, match_id: int | None = None) -> bool:
    key = json.dumps(detail, sort_keys=True, ensure_ascii=False, default=str)
    exists = conn.execute(
        "SELECT 1 FROM data_issue WHERE kind = %s AND resolved_at IS NULL AND detail = %s::jsonb", (kind, key)
    ).fetchone()
    if exists:
        return False
    conn.execute("INSERT INTO data_issue (severity, kind, match_id, detail) VALUES (%s, %s, %s, %s)",
                 (severity, kind, match_id, key))
    return True


def check_stale_scheduled(conn, hours: int = 36) -> int:
    """시작 시각이 한참 지났는데 아직 'scheduled'인 경기 = 결과 누락(또는 연기 미반영)."""
    rows = conn.execute(
        """SELECT m.id, m.sport, l.code AS league, m.kickoff_at, th.name AS home, ta.name AS away
           FROM match m JOIN league l ON l.id = m.league_id
           JOIN team th ON th.id = m.home_team_id JOIN team ta ON ta.id = m.away_team_id
           WHERE m.status IN ('scheduled', 'live') AND m.kickoff_at < now() - make_interval(hours => %s)""",
        (hours,),
    ).fetchall()
    return sum(_open_issue(conn, "result_missing", "warning",
                           {"match_id": r["id"], "league": r["league"], "kickoff": r["kickoff_at"], "home": r["home"], "away": r["away"]},
                           r["id"]) for r in rows)


def check_near_duplicates(conn, days: int = 3) -> int:
    """같은 리그·같은 대진이 며칠 사이에 두 번 = 다른 공급업체 ID로 들어온 같은 경기일 수 있다(야구 연전은 제외)."""
    rows = conn.execute(
        """SELECT a.id AS a, b.id AS b, l.code AS league, a.match_date AS da, b.match_date AS db
           FROM match a JOIN match b ON a.league_id = b.league_id AND a.home_team_id = b.home_team_id
                AND a.away_team_id = b.away_team_id AND a.id < b.id
                AND abs(a.match_date - b.match_date) <= %s
           JOIN league l ON l.id = a.league_id
           WHERE a.sport IN ('football', 'volleyball')""",
        (days,),
    ).fetchall()
    return sum(_open_issue(conn, "possible_duplicate", "warning", dict(r)) for r in rows)


def check_round_robin(conn) -> int:
    """축구 리그 시즌이 끝났으면 팀마다 경기 수가 같고, 모든 짝이 홈·원정 한 번씩이어야 한다."""
    added = 0
    seasons = conn.execute(
        """SELECT s.id, l.code, s.label, count(*) AS n, count(*) FILTER (WHERE m.status = 'finished') AS done
           FROM season s JOIN league l ON l.id = s.league_id JOIN match m ON m.season_id = s.id
           WHERE l.sport = 'football' GROUP BY s.id, l.code, s.label"""
    ).fetchall()
    for s in seasons:
        teams = conn.execute(
            """SELECT t, count(*) AS games FROM (
                 SELECT home_team_id AS t FROM match WHERE season_id = %(s)s AND status = 'finished'
                 UNION ALL SELECT away_team_id FROM match WHERE season_id = %(s)s AND status = 'finished') x GROUP BY t""",
            {"s": s["id"]},
        ).fetchall()
        n = len(teams)
        if n < 2 or s["done"] < n * (n - 1):   # 아직 끝나지 않은 시즌
            continue
        games = {r["games"] for r in teams}
        pairs = conn.execute(
            "SELECT count(*) AS c FROM (SELECT home_team_id, away_team_id FROM match WHERE season_id = %s AND status = 'finished' GROUP BY 1, 2 HAVING count(*) > 1) x",
            (s["id"],),
        ).fetchone()["c"]
        if games != {2 * (n - 1)} or pairs:
            added += _open_issue(conn, "round_robin_broken", "error",
                                 {"league": s["code"], "season": s["label"], "teams": n, "games_per_team": sorted(games), "repeated_pairs": pairs})
    return added


def resolve_fixed(conn) -> int:
    """결과가 들어온 경기의 '결과 누락' 문제는 자동으로 닫는다."""
    return conn.execute(
        """UPDATE data_issue d SET resolved_at = now() FROM match m
           WHERE d.kind = 'result_missing' AND d.resolved_at IS NULL AND d.match_id = m.id AND m.status IN ('finished', 'postponed', 'cancelled')"""
    ).rowcount


def run_all(conn: psycopg.Connection) -> dict[str, int]:
    out = {
        "resolved": resolve_fixed(conn),
        "result_missing": check_stale_scheduled(conn),
        "possible_duplicate": check_near_duplicates(conn),
        "round_robin_broken": check_round_robin(conn),
    }
    conn.commit()
    return out
