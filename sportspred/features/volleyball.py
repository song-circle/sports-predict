"""배구 변수: 세트·점수 득실, 공격 성공률·효율, 블로킹, 서브, 리시브, 디그, 주전 결장, 휴식, Elo.

- 공격 성공률 = 성공/시도, 공격 효율 = (성공 − 범실 − 블로킹 당함)/시도. 상대에게 허용한 공격 성공률(수비력)도 따로 본다.
- 블로킹·서브 에이스·서브 범실은 세트당. 리시브 효율 = 정확/시도, 디그 성공률 = 성공/시도.
- 결장: 최근 경기 평균 득점 5점 이상인 선수가 이 경기 명단(출전)에 없으면 그 선수의 평균 득점을 더한다.
남자부·여자부는 리그가 다르지만 같은 방식으로 계산한다(팀이 겹치지 않음).
"""
from __future__ import annotations

import pandas as pd

from sportspred.features.common import EW, Elo, TeamLog, days_between, load_players, walk
from sportspred.models.base import ModelSpec

ALPHA = 0.12
KEY_PTS = 5.0

FEATURES = [
    "elo_diff", "elo_p_home",
    "set_ratio_h", "set_ratio_a", "pt_ratio_h", "pt_ratio_a",
    "att_sr_h", "att_sr_a", "att_eff_h", "att_eff_a", "opp_att_sr_h", "opp_att_sr_a",
    "blk_ps_h", "blk_ps_a", "ace_ps_h", "ace_ps_a", "serr_ps_h", "serr_ps_a",
    "recv_h", "recv_a", "dig_h", "dig_a",
    "win10_h", "win10_a", "home_win_h", "away_win_a",
    "rest_h", "rest_a", "miss_pts_h", "miss_pts_a",
    "games_h", "games_a",
]

MODELS = [
    ModelSpec("volleyball", "base_rate", 1, "학습 기간 홈 승률(기준선)", "base_rate"),
    ModelSpec("volleyball", "elo_logit", 1, "Elo 점수 차 → 로지스틱 회귀", "logit", ["elo_diff"]),
    ModelSpec("volleyball", "logit_full", 1, "세트·공격·블로킹·서브·리시브·결장·Elo 전체 변수 로지스틱 회귀(표준화, L2)", "logit",
              FEATURES, {"C": 0.01}, primary=True),
    ModelSpec("volleyball", "gbm", 1, "전체 변수 그래디언트 부스팅(얕은 트리)", "gbm", FEATURES, {"min_samples_leaf": 60}),
]

DEFAULTS = {"att_sr": 0.48, "att_eff": 0.30, "opp_att_sr": 0.48, "blk_ps": 2.2, "ace_ps": 1.1, "serr_ps": 4.0,
            "recv": 0.38, "dig": 0.80, "set_ratio": 0.5, "pt_ratio": 0.5}


def _div(a, b):
    return a / b if a is not None and b else None


class VolleyballState:
    def __init__(self, players: dict[int, dict[int, list[dict]]]):
        self.players = players
        self.elo = Elo(k=32, home_adv=30, season_regress=0.3, mov=True)
        self.log = TeamLog(maxlen=40)
        self.ew = {k: EW(ALPHA, d) for k, d in DEFAULTS.items()}
        self.last_date: dict[int, pd.Timestamp] = {}
        self.p_pts = EW(0.2, 0.0)
        self.p_last: dict[tuple[int, str], int] = {}
        self.team_games: dict[int, int] = {}
        self.roster: dict[int, set[str]] = {}

    def _missing(self, r, team: int) -> float:
        n = self.team_games.get(team, 0)
        key_players = [(pid, self.p_pts.get((team, pid))) for pid in self.roster.get(team, ())
                       if n - self.p_last.get((team, pid), -99) <= 5 and self.p_pts.get((team, pid)) >= KEY_PTS]
        if not key_players or r.status != "finished":
            return 0.0
        lines = self.players.get(r.match_id, {}).get(team)
        if not lines:
            return 0.0
        played = {x["pid"] for x in lines if x.get("started") or (x.get("pts") or 0) > 0 or (x.get("attack_att") or 0) > 0}
        return sum(p for pid, p in key_players if pid not in played)

    def features(self, r) -> dict:
        h, a = r.home_id, r.away_id
        rh, ra = self.elo.get(h, r.season), self.elo.get(a, r.season)
        f = {}
        for k, v in self.ew.items():
            f[f"{k}_h"], f[f"{k}_a"] = v.get(h), v.get(a)
        rest = {}
        for t, s in ((h, "h"), (a, "a")):
            rest[f"rest_{s}"] = min(days_between(r.kickoff_at, self.last_date[t]), 10.0) if t in self.last_date else 10.0
        return {
            "elo_diff": rh - ra, "elo_p_home": self.elo.expected_home(rh, ra), **f, **rest,
            "win10_h": TeamLog.mean(self.log.last(h, 10), "win", 0.5), "win10_a": TeamLog.mean(self.log.last(a, 10), "win", 0.5),
            "home_win_h": TeamLog.mean(self.log.last(h, 10, "home"), "win", 0.55),
            "away_win_a": TeamLog.mean(self.log.last(a, 10, "away"), "win", 0.45),
            "miss_pts_h": self._missing(r, h), "miss_pts_a": self._missing(r, a),
            "games_h": min(len(self.log.games[h]), 40), "games_a": min(len(self.log.games[a]), 40),
        }

    def update(self, r) -> None:
        h, a, hs_, as_ = r.home_id, r.away_id, int(r.home_score), int(r.away_score)
        self.elo.update(h, a, r.season, 1.0 if hs_ > as_ else 0.0, hs_ - as_)
        st_h, st_a = r.home_stats or {}, r.away_stats or {}
        n_sets = hs_ + as_
        for t, venue, sw, sl, me, opp in ((h, "home", hs_, as_, st_h, st_a), (a, "away", as_, hs_, st_a, st_h)):
            self.log.add(t, {"venue": venue, "win": 1.0 if sw > sl else 0.0})
            e = self.ew
            e["set_ratio"].add(t, sw / n_sets)
            pf, pa = me.get("points_total"), opp.get("points_total")
            e["pt_ratio"].add(t, _div(pf, (pf or 0) + (pa or 0)))
            att = me.get("attack_att")
            e["att_sr"].add(t, _div(me.get("attack_kill"), att))
            if att:
                e["att_eff"].add(t, (me.get("attack_kill", 0) - me.get("attack_err", 0) - me.get("attack_blocked", 0)) / att)
            e["opp_att_sr"].add(t, _div(opp.get("attack_kill"), opp.get("attack_att")))
            e["blk_ps"].add(t, _div(me.get("block_point"), n_sets))
            e["ace_ps"].add(t, _div(me.get("serve_ace"), n_sets))
            e["serr_ps"].add(t, _div(me.get("serve_err"), n_sets))
            e["recv"].add(t, _div(me.get("recv_good"), me.get("recv_att")))
            e["dig"].add(t, _div(me.get("dig_ok"), me.get("dig_att")))
            self.team_games[t] = self.team_games.get(t, 0) + 1
            for x in self.players.get(r.match_id, {}).get(t, []):
                if not (x.get("started") or (x.get("pts") or 0) > 0 or (x.get("attack_att") or 0) > 0):
                    continue
                key = (t, x["pid"])
                self.p_pts.add(key, x.get("pts") or 0)
                self.p_last[key] = self.team_games[t]
                self.roster.setdefault(t, set()).add(x["pid"])
            self.last_date[t] = r.kickoff_at


def build(df: pd.DataFrame, conn) -> pd.DataFrame:
    st = VolleyballState(load_players(conn, "volleyball"))
    return walk(df, st.features, st.update)
