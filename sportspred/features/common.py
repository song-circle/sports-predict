"""종목 공통 변수 계산 도구.

데이터 누수 방지 원칙: 경기를 시작 시각 순서로 한 번 훑으면서, **같은 시각에 시작하는 경기들의 변수를 먼저 모두 계산한 뒤**
그 경기들의 결과로 상태를 갱신한다. 그래서 어떤 경기의 변수에도 그 경기 자신이나 이후 경기의 결과가 들어가지 않는다.
예정 경기(결과 없음)는 변수만 계산하고 상태는 바꾸지 않는다.
"""
from __future__ import annotations

import json
from collections import defaultdict, deque
from datetime import datetime
from typing import Callable, Iterable

import numpy as np
import pandas as pd


def load_matches(conn, sport: str, leagues: Iterable[str] | None = None) -> pd.DataFrame:
    rows = conn.execute(
        """SELECT m.id AS match_id, l.code AS league, s.label AS season, m.kickoff_at, m.status,
                  m.home_team_id AS home_id, m.away_team_id AS away_id, th.name AS home, ta.name AS away,
                  m.home_score, m.away_score, m.result,
                  hs.stats AS home_stats, aws.stats AS away_stats
           FROM match m JOIN league l ON l.id = m.league_id JOIN season s ON s.id = m.season_id
           JOIN team th ON th.id = m.home_team_id JOIN team ta ON ta.id = m.away_team_id
           LEFT JOIN team_match_stat hs ON hs.match_id = m.id AND hs.team_id = m.home_team_id
           LEFT JOIN team_match_stat aws ON aws.match_id = m.id AND aws.team_id = m.away_team_id
           WHERE m.sport = %s AND (%s::text[] IS NULL OR l.code = ANY(%s::text[])) AND m.status IN ('finished', 'scheduled')
           ORDER BY m.kickoff_at, m.id""",
        (sport, list(leagues) if leagues else None, list(leagues) if leagues else None),
    ).fetchall()
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    for c in ("home_stats", "away_stats"):
        df[c] = df[c].apply(lambda v: v if isinstance(v, dict) else (json.loads(v) if isinstance(v, str) else {}))
    df["kickoff_at"] = pd.to_datetime(df["kickoff_at"], utc=True)
    return df


MARKET_BOOK = {"football": "market_avg", "basketball": "espn_%"}   # 종목별 기준선 배당(LIKE 패턴)


def market_probs(conn, sport: str, bookmaker: str | None = None, kind: str = "pre") -> dict[int, dict[str, float]]:
    """배당의 역수를 합이 1이 되게 나눈 시장 확률(마진 제거). 비교 기준선으로만 쓴다."""
    bookmaker = bookmaker or MARKET_BOOK.get(sport)
    if not bookmaker:
        return {}
    rows = conn.execute(
        """SELECT o.match_id, o.outcome, o.price FROM odds o JOIN match m ON m.id = o.match_id
           WHERE m.sport = %s AND o.bookmaker LIKE %s AND o.kind = %s""",
        (sport, bookmaker, kind),
    ).fetchall()
    inv: dict[int, dict[str, float]] = defaultdict(dict)
    for r in rows:
        inv[r["match_id"]][r["outcome"]] = 1.0 / float(r["price"])
    return {mid: {k: v / sum(d.values()) for k, v in d.items()} for mid, d in inv.items()}


def load_players(conn, sport: str) -> dict[int, dict[int, list[dict]]]:
    """match_id → team_id → 선수 기록 목록(선발 먼저). 기록에 pid(공급업체 선수 id)·minutes·started 포함."""
    rows = conn.execute(
        """SELECT pm.match_id, pm.team_id, pm.started, pm.minutes, pm.stats, pa.external_id AS pid
           FROM player_match pm JOIN match m ON m.id = pm.match_id
           JOIN player_alias pa ON pa.player_id = pm.player_id
           WHERE m.sport = %s""", (sport,)).fetchall()
    out: dict[int, dict[int, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        line = {**(r["stats"] or {}), "pid": r["pid"], "started": bool(r["started"]),
                "minutes": float(r["minutes"]) if r["minutes"] is not None else 0.0}
        lst = out[r["match_id"]][r["team_id"]]
        if line["started"]:
            lst.insert(0, line)
        else:
            lst.append(line)
    return out


class EW:
    """지수 가중 평균(최근 경기일수록 크게). n이 적으면 기본값 쪽으로."""

    def __init__(self, alpha: float, default: float):
        self.alpha, self.default = alpha, default
        self.v: dict = {}

    def get(self, key) -> float:
        return self.v.get(key, self.default)

    def add(self, key, x: float | None) -> None:
        if x is None:
            return
        self.v[key] = x if key not in self.v else (1 - self.alpha) * self.v[key] + self.alpha * x


class Elo:
    """Elo 점수. 시즌이 바뀌면 평균 쪽으로 일부 되돌린다(선수 이동 반영). mov: 점수 차 가중."""

    def __init__(self, k: float = 20, home_adv: float = 60, base: float = 1500, new_team: float = 1450,
                 season_regress: float = 0.2, mov: bool = True):
        self.k, self.home_adv, self.base, self.new_team, self.regress, self.mov = k, home_adv, base, new_team, season_regress, mov
        self.rating: dict[int, float] = {}
        self.season_of: dict[int, str] = {}
        self.first_season: str | None = None

    def get(self, team: int, season: str) -> float:
        if self.first_season is None:
            self.first_season = season
        if team not in self.rating:
            # 자료 첫 시즌의 팀은 평균, 나중에 처음 나타난 팀(승격 팀)은 조금 낮게
            self.rating[team] = self.base if season == self.first_season else self.new_team
            self.season_of[team] = season
        elif self.season_of[team] != season:
            self.rating[team] = (1 - self.regress) * self.rating[team] + self.regress * self.base
            self.season_of[team] = season
        return self.rating[team]

    def expected_home(self, rh: float, ra: float) -> float:
        return 1.0 / (1.0 + 10 ** ((ra - rh - self.home_adv) / 400))

    def update(self, home: int, away: int, season: str, score_home: float, margin: float) -> None:
        rh, ra = self.get(home, season), self.get(away, season)
        e = self.expected_home(rh, ra)
        mult = np.log(abs(margin) + 1) + 1 if self.mov else 1.0
        d = self.k * mult * (score_home - e)
        self.rating[home] = rh + d
        self.rating[away] = ra - d


class TeamLog:
    """팀별 최근 경기 기록(최근 N개). venue='home'/'away'."""

    def __init__(self, maxlen: int = 20):
        self.games: dict[int, deque] = defaultdict(lambda: deque(maxlen=maxlen))

    def add(self, team: int, row: dict) -> None:
        self.games[team].append(row)

    def last(self, team: int, n: int, venue: str | None = None) -> list[dict]:
        g = [x for x in self.games[team] if venue is None or x["venue"] == venue]
        return g[-n:]

    @staticmethod
    def mean(games: list[dict], key: str, default: float) -> float:
        vals = [x[key] for x in games if x.get(key) is not None]
        return float(np.mean(vals)) if vals else default


def walk(df: pd.DataFrame, features_fn: Callable[[pd.Series], dict], update_fn: Callable[[pd.Series], None],
         batch_end: Callable[[], None] | None = None) -> pd.DataFrame:
    """시작 시각이 같은 경기 묶음마다: 변수 계산 → (끝난 경기만) 상태 갱신."""
    out = []
    for _, group in df.groupby("kickoff_at", sort=True):
        feats = [{"match_id": r.match_id, **features_fn(r)} for r in group.itertuples(index=False)]
        out.extend(feats)
        for r in group.itertuples(index=False):
            if r.status == "finished":
                update_fn(r)
        if batch_end:
            batch_end()
    return df.merge(pd.DataFrame(out), on="match_id", how="left")


def days_between(a: datetime, b: datetime) -> float:
    return (a - b).total_seconds() / 86400.0
