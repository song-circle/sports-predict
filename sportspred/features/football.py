"""축구 변수: 최근 경기력·득실점, 홈/원정 성적, 상대 전적, 공격·수비 지표(슈팅·유효슈팅), 휴식일, Elo, 포아송 기대 득점.

선수 출전·부상 변수는 그 정보를 주는 공급업체(예: API-Football)가 연결됐을 때만 채워진다(docs/models/football.md).
"""
from __future__ import annotations

from collections import defaultdict, deque

import numpy as np
import pandas as pd
from scipy.stats import poisson

from sportspred.features.common import Elo, TeamLog, days_between, walk

OUTCOMES = ["home", "draw", "away"]
FORM_N = 6        # 최근 경기 수
VENUE_N = 5       # 홈(원정) 경기만 본 최근 경기 수
H2H_N = 5
EW = 0.08         # 포아송 공격·수비 세기 지수 가중(경기당)

FEATURES = [
    "elo_diff", "elo_p_home",
    "ppg_h", "ppg_a", "gf_h", "ga_h", "gf_a", "ga_a",
    "sot_for_h", "sot_against_h", "sot_for_a", "sot_against_a", "shots_for_h", "shots_for_a",
    "home_ppg_h", "away_ppg_a",
    "h2h_pts_h", "h2h_n",
    "rest_h", "rest_a",
    "pois_home", "pois_draw", "pois_away", "lambda_h", "lambda_a",
    "games_h", "games_a",
]


def _pts(gf: int, ga: int) -> int:
    return 3 if gf > ga else 1 if gf == ga else 0


def poisson_probs(lh: float, la: float, max_goals: int = 10) -> tuple[float, float, float]:
    g = np.arange(max_goals + 1)
    m = np.outer(poisson.pmf(g, lh), poisson.pmf(g, la))
    ph, pd_, pa = np.tril(m, -1).sum(), np.trace(m), np.triu(m, 1).sum()
    s = ph + pd_ + pa
    return ph / s, pd_ / s, pa / s


class FootballState:
    def __init__(self):
        self.elo = Elo(k=20, home_adv=60, mov=True)
        self.log = TeamLog(maxlen=30)
        self.h2h: dict[frozenset, deque] = defaultdict(lambda: deque(maxlen=H2H_N))
        # 리그 평균 득점(홈·원정)과 팀별 공격·수비 세기(리그 평균 = 1)
        self.league_avg: dict[str, list[float]] = defaultdict(lambda: [1.5, 1.2])
        self.att: dict[int, float] = defaultdict(lambda: 1.0)
        self.dfn: dict[int, float] = defaultdict(lambda: 1.0)
        self.last_date: dict[int, pd.Timestamp] = {}

    # ---- 변수 (경기 전 상태만 사용)
    def features(self, r) -> dict:
        h, a = r.home_id, r.away_id
        rh, ra = self.elo.get(h, r.season), self.elo.get(a, r.season)
        lh_avg, la_avg = self.league_avg[r.league]
        lam_h = lh_avg * self.att[h] * self.dfn[a]
        lam_a = la_avg * self.att[a] * self.dfn[h]
        ph, pdr, pa = poisson_probs(lam_h, lam_a)
        fh, fa = self.log.last(h, FORM_N), self.log.last(a, FORM_N)
        meet = [x for x in self.h2h[frozenset((h, a))]]
        h2h_pts = [(_pts(x[1], x[2]) if x[0] == h else _pts(x[2], x[1])) for x in meet]
        m = TeamLog.mean
        return {
            "elo_diff": rh - ra,
            "elo_p_home": self.elo.expected_home(rh, ra),
            "ppg_h": m(fh, "pts", 1.35), "ppg_a": m(fa, "pts", 1.35),
            "gf_h": m(fh, "gf", 1.35), "ga_h": m(fh, "ga", 1.35), "gf_a": m(fa, "gf", 1.35), "ga_a": m(fa, "ga", 1.35),
            "sot_for_h": m(fh, "sot_f", 4.5), "sot_against_h": m(fh, "sot_a", 4.5),
            "sot_for_a": m(fa, "sot_f", 4.5), "sot_against_a": m(fa, "sot_a", 4.5),
            "shots_for_h": m(fh, "sh_f", 12.5), "shots_for_a": m(fa, "sh_f", 12.5),
            "home_ppg_h": m(self.log.last(h, VENUE_N, "home"), "pts", 1.6),
            "away_ppg_a": m(self.log.last(a, VENUE_N, "away"), "pts", 1.1),
            "h2h_pts_h": float(np.mean(h2h_pts)) if h2h_pts else 1.35, "h2h_n": len(h2h_pts),
            "rest_h": min(days_between(r.kickoff_at, self.last_date[h]), 14.0) if h in self.last_date else 14.0,
            "rest_a": min(days_between(r.kickoff_at, self.last_date[a]), 14.0) if a in self.last_date else 14.0,
            "pois_home": ph, "pois_draw": pdr, "pois_away": pa, "lambda_h": lam_h, "lambda_a": lam_a,
            "games_h": min(len(self.log.games[h]), 30), "games_a": min(len(self.log.games[a]), 30),
        }

    # ---- 끝난 경기로 상태 갱신
    def update(self, r) -> None:
        h, a, hg, ag = r.home_id, r.away_id, int(r.home_score), int(r.away_score)
        hs, as_ = r.home_stats or {}, r.away_stats or {}
        self.elo.update(h, a, r.season, 1.0 if hg > ag else 0.5 if hg == ag else 0.0, hg - ag)
        self.log.add(h, {"venue": "home", "gf": hg, "ga": ag, "pts": _pts(hg, ag), "sot_f": hs.get("shots_on_target"),
                         "sot_a": as_.get("shots_on_target"), "sh_f": hs.get("shots")})
        self.log.add(a, {"venue": "away", "gf": ag, "ga": hg, "pts": _pts(ag, hg), "sot_f": as_.get("shots_on_target"),
                         "sot_a": hs.get("shots_on_target"), "sh_f": as_.get("shots")})
        self.h2h[frozenset((h, a))].append((h, hg, ag))
        avg = self.league_avg[r.league]
        lam_h = avg[0] * self.att[h] * self.dfn[a]
        lam_a = avg[1] * self.att[a] * self.dfn[h]
        # 기대보다 많이 넣으면 공격 세기↑, 많이 내주면 수비 세기(실점 배수)↑
        self.att[h] *= (1 - EW) + EW * (hg + 0.5) / (lam_h + 0.5)
        self.att[a] *= (1 - EW) + EW * (ag + 0.5) / (lam_a + 0.5)
        self.dfn[a] *= (1 - EW) + EW * (hg + 0.5) / (lam_h + 0.5)
        self.dfn[h] *= (1 - EW) + EW * (ag + 0.5) / (lam_a + 0.5)
        avg[0] = 0.995 * avg[0] + 0.005 * hg
        avg[1] = 0.995 * avg[1] + 0.005 * ag
        self.last_date[h] = self.last_date[a] = r.kickoff_at


def build(df: pd.DataFrame, conn=None) -> pd.DataFrame:
    """경기 표에 변수 열을 붙여 돌려준다(경기 전 정보만)."""
    st = FootballState()
    return walk(df, st.features, st.update)
