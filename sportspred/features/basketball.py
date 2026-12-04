"""농구 변수: 효율(공격·수비 레이팅, 페이스, 4요소), 선수 결장, 휴식·연전, Elo.

- 공격 소유권(possessions) = FGA − ORB + TOV + 0.44·FTA (두 팀 평균). 공격 레이팅 = 100·득점/소유권.
- 4요소(Four Factors): eFG% = (FGM + 0.5·3PM)/FGA, 턴오버율 = TOV/소유권, 공격 리바운드율 = ORB/(ORB+상대 DRB), 자유투 비율 = FTA/FGA.
- 결장: 팀의 최근 10경기 로테이션 선수(평균 12분 이상) 중 이 경기에 나오지 않는 선수의 평균 출전 시간·득점 합.
  끝난 경기는 실제 출전 명단(경기 시작 30분 전 발표)을, 예정 경기는 부상자 명단의 'Out' 선수를 쓴다.
"""
from __future__ import annotations

import pandas as pd

from sportspred.features.common import EW, Elo, TeamLog, days_between, load_players, walk
from sportspred.models.base import ModelSpec

ALPHA = 0.08          # 효율 지수 가중(경기당)
ROT_MIN = 12.0        # 로테이션 기준 평균 출전 시간(분)
ROT_WINDOW = 10       # 로테이션 판단에 보는 최근 팀 경기 수

FEATURES = [
    "elo_diff", "elo_p_home",
    "ortg_h", "drtg_h", "ortg_a", "drtg_a", "net_diff", "pace_h", "pace_a",
    "efg_h", "efg_a", "efg_allowed_h", "efg_allowed_a", "tov_h", "tov_a", "orb_h", "orb_a", "ftr_h", "ftr_a",
    "win10_h", "win10_a", "home_win_h", "away_win_a",
    "rest_h", "rest_a", "b2b_h", "b2b_a",
    "miss_min_h", "miss_min_a", "miss_pts_h", "miss_pts_a", "miss_top_h", "miss_top_a",
    "games_h", "games_a",
]

MODELS = [
    ModelSpec("basketball", "base_rate", 1, "학습 기간 홈 승률(기준선)", "base_rate"),
    ModelSpec("basketball", "elo_logit", 1, "Elo 점수 차 → 로지스틱 회귀", "logit", ["elo_diff"]),
    ModelSpec("basketball", "logit_full", 1, "효율·4요소·결장·휴식·Elo 전체 변수 로지스틱 회귀(표준화, L2)", "logit", FEATURES,
              {"C": 0.05}, primary=True),
    ModelSpec("basketball", "logit_no_absence", 1, "logit_full에서 결장 변수만 뺀 비교 모델(결장 정보의 값어치 측정)", "logit",
              [f for f in FEATURES if not f.startswith("miss_")], {"C": 0.05}),
    ModelSpec("basketball", "gbm", 1, "전체 변수 그래디언트 부스팅(얕은 트리)", "gbm", FEATURES, {"min_samples_leaf": 100}),
]


def possessions(t: dict, o: dict) -> float | None:
    def one(x):
        if not x.get("fga"):
            return None
        return x["fga"] - x.get("orb", 0) + x.get("tov", 0) + 0.44 * x.get("fta", 0)
    a, b = one(t), one(o)
    if a is None or b is None:
        return None
    return (a + b) / 2


class BasketballState:
    def __init__(self, players: dict[int, dict[int, list[dict]]]):
        self.players = players
        self.elo = Elo(k=20, home_adv=70, season_regress=0.25, mov=True)
        self.log = TeamLog(maxlen=40)
        self.ew = {k: EW(ALPHA, d) for k, d in (("ortg", 112.0), ("drtg", 112.0), ("pace", 99.0), ("efg", 0.53),
                                                ("efg_allowed", 0.53), ("tov", 0.13), ("orb", 0.25), ("ftr", 0.25))}
        self.last_date: dict[int, pd.Timestamp] = {}
        self.team_games: dict[int, int] = {}
        # (팀, 선수) → 지수 평균 출전 시간·득점, 마지막으로 뛴 팀 경기 번호
        self.p_min = EW(0.15, 0.0)
        self.p_pts = EW(0.15, 0.0)
        self.p_last: dict[tuple[int, str], int] = {}
        self.roster: dict[int, set[str]] = {}

    def _rotation(self, team: int) -> list[tuple[str, float, float]]:
        n = self.team_games.get(team, 0)
        out = []
        for pid in self.roster.get(team, ()):
            key = (team, pid)
            if n - self.p_last.get(key, -99) <= ROT_WINDOW and self.p_min.get(key) >= ROT_MIN:
                out.append((pid, self.p_min.get(key), self.p_pts.get(key)))
        return out

    def _missing(self, r, team: int, side: str) -> tuple[float, float, float]:
        rot = self._rotation(team)
        if not rot:
            return 0.0, 0.0, 0.0
        if r.status == "finished":
            lines = self.players.get(r.match_id, {}).get(team)
            if not lines:
                return 0.0, 0.0, 0.0
            played = {x["pid"] for x in lines if x.get("minutes", 0) > 0}
            absent = [p for p in rot if p[0] not in played]
        else:
            stats = r.home_stats if side == "home" else r.away_stats
            out = set((stats or {}).get("out", []))
            absent = [p for p in rot if p[0] in out]
        return sum(p[1] for p in absent), sum(p[2] for p in absent), max((p[2] for p in absent), default=0.0)

    def features(self, r) -> dict:
        h, a = r.home_id, r.away_id
        rh, ra = self.elo.get(h, r.season), self.elo.get(a, r.season)
        e = {k: (v.get(h), v.get(a)) for k, v in self.ew.items()}
        mh, ma = self._missing(r, h, "home"), self._missing(r, a, "away")
        fh, fa = self.log.last(h, 10), self.log.last(a, 10)
        rest = {}
        for t, s in ((h, "h"), (a, "a")):
            d = days_between(r.kickoff_at, self.last_date[t]) if t in self.last_date else 7.0
            rest[f"rest_{s}"] = min(d, 7.0)
            rest[f"b2b_{s}"] = 1.0 if d < 1.5 else 0.0
        return {
            "elo_diff": rh - ra, "elo_p_home": self.elo.expected_home(rh, ra),
            "ortg_h": e["ortg"][0], "drtg_h": e["drtg"][0], "ortg_a": e["ortg"][1], "drtg_a": e["drtg"][1],
            "net_diff": (e["ortg"][0] - e["drtg"][0]) - (e["ortg"][1] - e["drtg"][1]),
            "pace_h": e["pace"][0], "pace_a": e["pace"][1],
            "efg_h": e["efg"][0], "efg_a": e["efg"][1], "efg_allowed_h": e["efg_allowed"][0], "efg_allowed_a": e["efg_allowed"][1],
            "tov_h": e["tov"][0], "tov_a": e["tov"][1], "orb_h": e["orb"][0], "orb_a": e["orb"][1],
            "ftr_h": e["ftr"][0], "ftr_a": e["ftr"][1],
            "win10_h": TeamLog.mean(fh, "win", 0.5), "win10_a": TeamLog.mean(fa, "win", 0.5),
            "home_win_h": TeamLog.mean(self.log.last(h, 20, "home"), "win", 0.57),
            "away_win_a": TeamLog.mean(self.log.last(a, 20, "away"), "win", 0.43),
            **rest,
            "miss_min_h": mh[0], "miss_min_a": ma[0], "miss_pts_h": mh[1], "miss_pts_a": ma[1],
            "miss_top_h": mh[2], "miss_top_a": ma[2],
            "games_h": min(len(self.log.games[h]), 40), "games_a": min(len(self.log.games[a]), 40),
        }

    def update(self, r) -> None:
        h, a, hp, ap = r.home_id, r.away_id, int(r.home_score), int(r.away_score)
        self.elo.update(h, a, r.season, 1.0 if hp > ap else 0.0, abs(hp - ap) / 3.0)
        hs, as_ = r.home_stats or {}, r.away_stats or {}
        poss = possessions(hs, as_)
        for t, venue, pf, pa, me, opp in ((h, "home", hp, ap, hs, as_), (a, "away", ap, hp, as_, hs)):
            self.log.add(t, {"venue": venue, "win": 1.0 if pf > pa else 0.0})
            if poss:
                self.ew["ortg"].add(t, 100 * pf / poss)
                self.ew["drtg"].add(t, 100 * pa / poss)
                self.ew["pace"].add(t, poss)
                self.ew["tov"].add(t, me.get("tov", 0) / poss)
            if me.get("fga"):
                self.ew["efg"].add(t, (me["fgm"] + 0.5 * me.get("fg3m", 0)) / me["fga"])
                self.ew["ftr"].add(t, me.get("fta", 0) / me["fga"])
            if opp.get("fga"):
                self.ew["efg_allowed"].add(t, (opp["fgm"] + 0.5 * opp.get("fg3m", 0)) / opp["fga"])
            if me.get("orb") is not None and opp.get("drb") is not None and (me["orb"] + opp["drb"]):
                self.ew["orb"].add(t, me["orb"] / (me["orb"] + opp["drb"]))
            self.team_games[t] = self.team_games.get(t, 0) + 1
            for x in self.players.get(r.match_id, {}).get(t, []):
                if x.get("minutes", 0) <= 0:
                    continue
                key = (t, x["pid"])
                self.p_min.add(key, x["minutes"])
                self.p_pts.add(key, x.get("pts") or 0)
                self.p_last[key] = self.team_games[t]
                self.roster.setdefault(t, set()).add(x["pid"])
            self.last_date[t] = r.kickoff_at


def build(df: pd.DataFrame, conn) -> pd.DataFrame:
    st = BasketballState(load_players(conn, "basketball"))
    return walk(df, st.features, st.update)
