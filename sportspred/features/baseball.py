"""야구 변수: 선발 투수, 불펜, 타격, 최근 경기력, 홈/원정 성적, Elo.

- 선발 투수: 그 투수의 최근 선발 10경기 FIP(수비 영향을 뺀 투구 지표)·이닝, 휴식일. 표본이 적으면 리그 평균 쪽으로 당긴다(30이닝 가중).
  끝난 경기는 실제 선발, 예정 경기는 예고 선발(probable_pitcher)을 쓴다. 선발은 경기 전에 발표되므로 누수가 아니다.
- 불펜: 최근 15경기 구원 투수 합산 FIP, 최근 3일 구원 이닝(피로도).
- 타격: 최근 20경기 출루율(OBP)·장타율(SLG), 최근 10경기 승률·득실점 차.
"""
from __future__ import annotations

from collections import defaultdict, deque

import numpy as np
import pandas as pd

from sportspred.features.common import Elo, TeamLog, days_between, load_players, walk
from sportspred.models.base import ModelSpec

FIP_C = 3.15          # FIP 상수(리그 평균 ERA에 맞추는 값, 시즌마다 3.1~3.2)
LEAGUE_FIP = 4.2
SP_N = 10             # 선발 최근 등판 수
SP_PRIOR_IP = 30.0    # 축소 추정 가중(이닝)
PEN_N = 15
BAT_N = 20
FORM_N = 10

FEATURES = [
    "elo_diff", "elo_p_home",
    "sp_fip_h", "sp_fip_a", "sp_ip_h", "sp_ip_a", "sp_rest_h", "sp_rest_a", "sp_starts_h", "sp_starts_a",
    "pen_fip_h", "pen_fip_a", "pen_ip3_h", "pen_ip3_a",
    "obp_h", "obp_a", "slg_h", "slg_a",
    "win10_h", "win10_a", "rd10_h", "rd10_a",
    "home_win_h", "away_win_a",
    "games_h", "games_a",
]

# 홈 − 원정 차이 변수: 같은 정보를 절반의 계수로 담아 표본이 적은 야구에서 과적합을 줄인다
DIFF_OF = ["sp_fip", "sp_ip", "pen_fip", "pen_ip3", "obp", "slg", "win10", "rd10"]
DIFF_FEATURES = ["elo_diff"] + [f"{k}_d" for k in DIFF_OF]

MODELS = [
    ModelSpec("baseball", "base_rate", 1, "학습 기간 홈 승률(기준선)", "base_rate"),
    ModelSpec("baseball", "elo_logit", 1, "Elo 점수 차 → 로지스틱 회귀", "logit", ["elo_diff"]),
    ModelSpec("baseball", "logit_diff", 1, "선발·불펜·타격·최근 경기력의 홈−원정 차이 + Elo 로지스틱 회귀(강한 L2)", "logit",
              DIFF_FEATURES, {"C": 0.005}, primary=True),
    ModelSpec("baseball", "logit_full", 1, "선발·불펜·타격·Elo 전체 변수 로지스틱 회귀(표준화, L2)", "logit", FEATURES, {"C": 0.02}),
    ModelSpec("baseball", "gbm", 1, "전체 변수 그래디언트 부스팅(얕은 트리)", "gbm", FEATURES, {"min_samples_leaf": 120}),
]


def _ip(outs) -> float:
    return (outs or 0) / 3.0


def fip(lines: list[dict], prior_ip: float = 0.0) -> float:
    """FIP = (13·HR + 3·(BB+HBP) − 2·K) / IP + C. prior_ip만큼 리그 평균으로 당긴다."""
    ip = sum(_ip(x.get("outs")) for x in lines)
    raw = sum(13 * x.get("homeRuns", 0) + 3 * (x.get("baseOnBalls", 0) + x.get("hitByPitch", 0)) - 2 * x.get("strikeOuts", 0)
              for x in lines)
    if ip + prior_ip <= 0:
        return LEAGUE_FIP
    return (raw + (LEAGUE_FIP - FIP_C) * prior_ip) / (ip + prior_ip) + FIP_C


class BaseballState:
    def __init__(self, pitchers: dict[int, dict[int, list[dict]]]):
        self.pitchers = pitchers
        self.elo = Elo(k=6, home_adv=24, season_regress=0.33, mov=True)
        self.log = TeamLog(maxlen=40)
        self.sp: dict[str, deque] = defaultdict(lambda: deque(maxlen=SP_N))   # 투수 → 최근 선발 기록
        self.sp_last: dict[str, pd.Timestamp] = {}
        self.pen: dict[int, deque] = defaultdict(lambda: deque(maxlen=PEN_N))  # 팀 → 경기별 불펜 합계 (시각, 기록들)

    def _starter_id(self, r, side: str) -> str | None:
        team = r.home_id if side == "home" else r.away_id
        lines = self.pitchers.get(r.match_id, {}).get(team)
        if r.status == "finished" and lines and lines[0]["started"]:
            return lines[0]["pid"]
        stats = r.home_stats if side == "home" else r.away_stats
        pp = (stats or {}).get("probable_pitcher")
        return pp["id"] if pp else None

    def _sp_feats(self, pid: str | None, at) -> tuple[float, float, float, int]:
        if not pid or not self.sp[pid]:
            return LEAGUE_FIP, 5.2, 5.0, 0
        starts = list(self.sp[pid])
        ip = float(np.mean([_ip(x.get("outs")) for x in starts]))
        rest = min(days_between(at, self.sp_last[pid]), 10.0) if pid in self.sp_last else 5.0
        return fip(starts, SP_PRIOR_IP), ip, rest, len(starts)

    def _pen_feats(self, team: int, at) -> tuple[float, float]:
        games = list(self.pen[team])
        lines = [x for _, ls in games for x in ls]
        ip3 = sum(_ip(x.get("outs")) for t, ls in games if days_between(at, t) <= 3.0 for x in ls)
        return fip(lines, 15.0), ip3

    def features(self, r) -> dict:
        h, a = r.home_id, r.away_id
        rh, ra = self.elo.get(h, r.season), self.elo.get(a, r.season)
        sph = self._sp_feats(self._starter_id(r, "home"), r.kickoff_at)
        spa = self._sp_feats(self._starter_id(r, "away"), r.kickoff_at)
        pen_h, pen_a = self._pen_feats(h, r.kickoff_at), self._pen_feats(a, r.kickoff_at)
        bh, ba = self.log.last(h, BAT_N), self.log.last(a, BAT_N)
        fh, fa = self.log.last(h, FORM_N), self.log.last(a, FORM_N)
        m = TeamLog.mean

        def rate(games, num, den, default):
            n, d = sum(x.get(num) or 0 for x in games), sum(x.get(den) or 0 for x in games)
            return n / d if d else default

        return {
            "elo_diff": rh - ra, "elo_p_home": self.elo.expected_home(rh, ra),
            "sp_fip_h": sph[0], "sp_fip_a": spa[0], "sp_ip_h": sph[1], "sp_ip_a": spa[1],
            "sp_rest_h": sph[2], "sp_rest_a": spa[2], "sp_starts_h": sph[3], "sp_starts_a": spa[3],
            "pen_fip_h": pen_h[0], "pen_fip_a": pen_a[0], "pen_ip3_h": pen_h[1], "pen_ip3_a": pen_a[1],
            "obp_h": rate(bh, "on_base", "obp_den", 0.315), "obp_a": rate(ba, "on_base", "obp_den", 0.315),
            "slg_h": rate(bh, "tb", "ab", 0.400), "slg_a": rate(ba, "tb", "ab", 0.400),
            "win10_h": m(fh, "win", 0.5), "win10_a": m(fa, "win", 0.5),
            "rd10_h": m(fh, "rd", 0.0), "rd10_a": m(fa, "rd", 0.0),
            "home_win_h": m(self.log.last(h, BAT_N, "home"), "win", 0.54),
            "away_win_a": m(self.log.last(a, BAT_N, "away"), "win", 0.46),
            "games_h": min(len(self.log.games[h]), 40), "games_a": min(len(self.log.games[a]), 40),
        }

    def update(self, r) -> None:
        h, a, hs_, as_ = r.home_id, r.away_id, int(r.home_score), int(r.away_score)
        self.elo.update(h, a, r.season, 1.0 if hs_ > as_ else 0.0, min(abs(hs_ - as_), 6))
        for team, venue, rf, ra_, stats in ((h, "home", hs_, as_, r.home_stats), (a, "away", as_, hs_, r.away_stats)):
            bat = (stats or {}).get("batting", {})
            row = {"venue": venue, "win": 1.0 if rf > ra_ else 0.0, "rd": rf - ra_}
            if bat:
                row |= {"on_base": bat.get("hits", 0) + bat.get("baseOnBalls", 0) + bat.get("hitByPitch", 0),
                        "obp_den": bat.get("atBats", 0) + bat.get("baseOnBalls", 0) + bat.get("hitByPitch", 0) + bat.get("sacFlies", 0),
                        "tb": bat.get("totalBases", 0), "ab": bat.get("atBats", 0)}
            self.log.add(team, row)
            lines = self.pitchers.get(r.match_id, {}).get(team, [])
            if lines and lines[0]["started"]:
                self.sp[lines[0]["pid"]].append(lines[0])
                self.sp_last[lines[0]["pid"]] = r.kickoff_at
                self.pen[team].append((r.kickoff_at, lines[1:]))
            elif lines:
                self.pen[team].append((r.kickoff_at, lines))


def build(df: pd.DataFrame, conn) -> pd.DataFrame:
    """경기 표에 변수 열을 붙여 돌려준다(경기 전 정보만). 투수 기록은 conn에서 읽는다."""
    st = BaseballState(load_players(conn, "baseball"))
    out = walk(df, st.features, st.update)
    for k in DIFF_OF:
        out[f"{k}_d"] = out[f"{k}_h"] - out[f"{k}_a"]
    return out
