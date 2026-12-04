"""야구: MLB Stats API (statsapi.mlb.com, 키 없음).

- 시즌 일정·결과: /api/v1/schedule?sportId=1&gameType=R&hydrate=probablePitcher,linescore (한 번에 한 시즌)
- 경기별 박스스코어: /api/v1/game/{gamePk}/boxscore — 팀 타격·투구 합계, 투수별 기록(첫 투수 = 선발)
MLB 데이터 이용 약관상 개인·비상업 용도. 상용 서비스는 라이선스 공급업체로 바꾼다(docs/vendors.md).
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Iterator

from sportspred.ingest.base import HttpClient, MatchRecord, PlayerLine

PROVIDER = "mlb_statsapi"
PROVIDER_NAME = "MLB Stats API"
LICENCE = "MLB Advanced Media 약관: 개인·비상업 용도. 상용은 Sportradar 등 라이선스 공급업체."
BASE = "https://statsapi.mlb.com/api/v1"

BAT_KEYS = ["runs", "hits", "doubles", "triples", "homeRuns", "baseOnBalls", "hitByPitch", "strikeOuts", "atBats",
            "sacFlies", "plateAppearances", "totalBases", "leftOnBase"]
PIT_KEYS = ["outs", "earnedRuns", "runs", "hits", "homeRuns", "baseOnBalls", "hitByPitch", "strikeOuts", "battersFaced", "numberOfPitches"]


def status_of(g: dict) -> str:
    st = g.get("status", {})
    detailed = (st.get("detailedState") or "").lower()
    if "postponed" in detailed or "suspended" in detailed:
        return "postponed"
    if "cancel" in detailed:
        return "cancelled"
    if st.get("abstractGameState") == "Final":
        return "finished"
    if st.get("abstractGameState") == "Live":
        return "live"
    return "scheduled"


def _pick(d: dict, keys: list[str]) -> dict:
    return {k: d[k] for k in keys if k in d}


def parse_game(g: dict, box: dict | None) -> MatchRecord:
    th, ta = g["teams"]["home"], g["teams"]["away"]
    status = status_of(g)
    kickoff = datetime.fromisoformat(g["gameDate"].replace("Z", "+00:00"))
    stats: dict[str, dict] = {"home": {}, "away": {}}
    for side, t in (("home", th), ("away", ta)):
        pp = t.get("probablePitcher")
        if pp:
            stats[side]["probable_pitcher"] = {"id": f"mlb:{pp['id']}", "name": pp.get("fullName")}
    ls = (g.get("linescore") or {}).get("teams", {})
    for side in ("home", "away"):
        if "errors" in ls.get(side, {}):
            stats[side]["errors"] = ls[side]["errors"]
    players: list[PlayerLine] = []
    if box:
        for side in ("home", "away"):
            bt = box["teams"][side]
            stats[side]["batting"] = _pick(bt["teamStats"]["batting"], BAT_KEYS)
            stats[side]["pitching"] = _pick(bt["teamStats"]["pitching"], PIT_KEYS)
            team_ext = str(bt["team"]["id"])
            for i, pid in enumerate(bt.get("pitchers", [])):
                p = bt["players"].get(f"ID{pid}")
                if not p:
                    continue
                ps = p.get("stats", {}).get("pitching", {})
                players.append(PlayerLine(f"mlb:{pid}", p["person"]["fullName"], team_ext, started=(i == 0),
                                          minutes=ps.get("outs", 0) / 3.0, stats={"role": "SP" if i == 0 else "RP", **_pick(ps, PIT_KEYS)}))
    return MatchRecord(
        sport="baseball", league_code="MLB", league_name="Major League Baseball", country="USA",
        season=str(g.get("seasonDisplay") or g.get("season")), external_id=str(g["gamePk"]), kickoff_at=kickoff,
        match_date=date.fromisoformat(g["officialDate"]), game_number=int(g.get("gameNumber", 1)),
        home_external_id=str(th["team"]["id"]), home_name=th["team"]["name"],
        away_external_id=str(ta["team"]["id"]), away_name=ta["team"]["name"],
        status=status, home_score=th.get("score") if status == "finished" else None,
        away_score=ta.get("score") if status == "finished" else None,
        team_stats={k: v for k, v in stats.items() if v}, players=players,
    )


class MLB:
    def __init__(self, http: HttpClient | None = None):
        self.http = http or HttpClient(min_interval=0.2)

    def schedule(self, start: str, end: str) -> list[dict]:
        r = self.http.get(f"{BASE}/schedule", {"sportId": 1, "gameType": "R", "startDate": start, "endDate": end,
                                               "hydrate": "probablePitcher,linescore"})
        games = [g for d in r.json().get("dates", []) for g in d["games"]]
        # 연기된 경기는 같은 gamePk가 원래 날짜·새 날짜에 두 번 나올 수 있다 → 마지막(최신) 것만
        by_pk = {}
        for g in games:
            by_pk[g["gamePk"]] = g
        return list(by_pk.values())

    def records(self, start: str, end: str, skip_box: set[str] = frozenset()) -> Iterator[MatchRecord]:
        for g in self.schedule(start, end):
            box = None
            if status_of(g) == "finished":
                if str(g["gamePk"]) in skip_box:
                    continue          # 이미 박스스코어까지 저장한 끝난 경기
                box = self.http.get(f"{BASE}/game/{g['gamePk']}/boxscore").json()
            yield parse_game(g, box)
