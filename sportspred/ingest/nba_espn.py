"""농구: ESPN 공개 JSON (site.api.espn.com, 키 없음).

- 날짜별 일정·결과: /scoreboard?dates=YYYYMMDD
- 경기별 요약: /summary?event={id} — 팀 박스스코어(효율 계산용), 선수별 출전 시간·득점·결장 사유, 부상자 명단, 머니라인 배당
ESPN 공개 JSON은 공식 API가 아니라 예고 없이 바뀔 수 있다. 상용 서비스는 Sportradar·Genius Sports 같은 라이선스 공급업체로 바꾼다(docs/vendors.md).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Iterator
from zoneinfo import ZoneInfo

from sportspred.ingest.base import HttpClient, MatchRecord, PlayerLine

PROVIDER = "espn_nba"
PROVIDER_NAME = "ESPN public JSON (NBA)"
LICENCE = "비공식 공개 JSON: 포트폴리오·연구 용도. 상용은 Sportradar 등 라이선스 공급업체."
BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
ET = ZoneInfo("America/New_York")

TEAM_KEYS = {
    "fieldGoalsMade-fieldGoalsAttempted": ("fgm", "fga"),
    "threePointFieldGoalsMade-threePointFieldGoalsAttempted": ("fg3m", "fg3a"),
    "freeThrowsMade-freeThrowsAttempted": ("ftm", "fta"),
    "offensiveRebounds": "orb", "defensiveRebounds": "drb", "assists": "ast", "steals": "stl",
    "blocks": "blk", "totalTurnovers": "tov", "fouls": "pf",
}


def season_label(year: int) -> str:
    """ESPN 시즌 연도(끝나는 해) 2026 → '2025-26'."""
    return f"{year - 1}-{str(year)[2:]}"


def undecided(ev: dict) -> bool:
    """아직 대진이 정해지지 않은 경기(NBA컵 토너먼트 등: 팀 id가 음수, 이름 'TBD')."""
    teams = [c.get("team", {}) for c in ev["competitions"][0]["competitors"]]
    return any(str(t.get("id", "")).startswith("-") or t.get("displayName") == "TBD" for t in teams)


def american_to_decimal(ml: float) -> float:
    return 1 + ml / 100 if ml > 0 else 1 + 100 / abs(ml)


def status_of(ev: dict) -> str:
    t = ev["status"]["type"]
    name = t.get("name", "")
    if "POSTPONED" in name:
        return "postponed"
    if "CANCELED" in name or "CANCELLED" in name:
        return "cancelled"
    if t.get("completed"):
        return "finished"
    if t.get("state") == "in":
        return "live"
    return "scheduled"


def _num(v: str):
    try:
        return int(v)
    except (TypeError, ValueError):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None


def team_box(team: dict) -> dict:
    out = {}
    for s in team.get("statistics", []):
        key = TEAM_KEYS.get(s["name"])
        if key is None:
            continue
        if isinstance(key, tuple):
            a, b = (s.get("displayValue") or "0-0").split("-")
            out[key[0]], out[key[1]] = int(a), int(b)
        else:
            out[key] = _num(s.get("displayValue"))
    return out


def parse_event(ev: dict, summary: dict | None) -> MatchRecord:
    comp = ev["competitions"][0]
    side = {c["homeAway"]: c for c in comp["competitors"]}
    h, a = side["home"], side["away"]
    status = status_of(ev)
    kickoff = datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
    stats: dict[str, dict] = {"home": {}, "away": {}}
    players: list[PlayerLine] = []
    odds = []
    if summary:
        by_team = {"home": h["team"]["id"], "away": a["team"]["id"]}
        rev = {v: k for k, v in by_team.items()}
        bs = summary.get("boxscore", {})
        for t in bs.get("teams", []):
            s = rev.get(t["team"]["id"])
            if s and status == "finished":
                stats[s].update(team_box(t))
        for block in bs.get("players", []):
            team_ext = block["team"]["id"]
            for st in block.get("statistics", [])[:1]:
                keys = st.get("keys", [])
                for ath in st.get("athletes", []):
                    if "id" not in ath.get("athlete", {}):
                        continue
                    pid, name = ath["athlete"]["id"], ath["athlete"]["displayName"]
                    if ath.get("didNotPlay") or not ath.get("stats"):
                        players.append(PlayerLine(f"espn:{pid}", name, team_ext, started=False, minutes=0.0,
                                                  stats={"dnp": ath.get("reason") or "DNP"}))
                        continue
                    vals = dict(zip(keys, ath["stats"]))
                    players.append(PlayerLine(f"espn:{pid}", name, team_ext, started=bool(ath.get("starter")),
                                              minutes=float(_num(vals.get("minutes")) or 0),
                                              stats={"pts": _num(vals.get("points")), "pm": _num(vals.get("plusMinus"))}))
        # 부상자 명단(경기 전에 알려진 정보): 예정 경기 변수에 쓴다
        for inj in summary.get("injuries", []):
            s = rev.get(inj.get("team", {}).get("id"))
            if not s:
                continue
            out = [f"espn:{x['athlete']['id']}" for x in inj.get("injuries", [])
                   if (x.get("status") or "").lower() == "out" and x.get("athlete")]
            if out and status != "finished":
                stats[s]["out"] = out
        pc = (summary.get("pickcenter") or [])[:1]
        for p in pc:
            hm, am = p.get("homeTeamOdds", {}).get("moneyLine"), p.get("awayTeamOdds", {}).get("moneyLine")
            if hm and am:
                bm = "espn_" + p.get("provider", {}).get("name", "book").lower().replace(" ", "")
                odds += [(bm, "ml", "home", "pre", round(american_to_decimal(hm), 4)),
                         (bm, "ml", "away", "pre", round(american_to_decimal(am), 4))]
    season_year = ev.get("season", {}).get("year") or kickoff.year
    return MatchRecord(
        sport="basketball", league_code="NBA", league_name="National Basketball Association", country="USA",
        season=season_label(int(season_year)), external_id=str(ev["id"]), kickoff_at=kickoff,
        match_date=kickoff.astimezone(ET).date(),
        home_external_id=h["team"]["id"], home_name=h["team"]["displayName"],
        away_external_id=a["team"]["id"], away_name=a["team"]["displayName"],
        status=status, home_score=int(h["score"]) if status == "finished" else None,
        away_score=int(a["score"]) if status == "finished" else None,
        team_stats={k: v for k, v in stats.items() if v}, players=players, odds=odds,
    )


class NBA:
    def __init__(self, http: HttpClient | None = None):
        self.http = http or HttpClient(min_interval=0.25)

    def scoreboard(self, d: date) -> list[dict]:
        r = self.http.get(f"{BASE}/scoreboard", {"dates": d.strftime("%Y%m%d"), "limit": 100})
        # 정규 시즌(type 2)만. 플레이오프·시범 경기는 성격이 달라 뺀다.
        return [e for e in r.json().get("events", []) if e.get("season", {}).get("type") == 2]

    def records(self, start: date, end: date, skip: set[str] = frozenset(), summaries_for_scheduled: bool = False) -> Iterator[MatchRecord]:
        d = start
        while d <= end:
            for ev in self.scoreboard(d):
                if undecided(ev):
                    continue
                st = status_of(ev)
                if st == "finished" and str(ev["id"]) in skip:
                    continue
                summary = None
                if st == "finished" or (st == "scheduled" and summaries_for_scheduled):
                    summary = self.http.get(f"{BASE}/summary", {"event": ev["id"]}).json()
                yield parse_event(ev, summary)
            d += timedelta(days=1)


def season_range(end_year: int) -> tuple[date, date]:
    """시즌(끝나는 해) 정규 시즌 날짜 범위. 보통 10월~4월이지만 2019-20(8월 버블)·2020-21(5월 종료)이 있어 8월까지 본다.
    정규 시즌이 아닌 경기(플레이오프)는 scoreboard에서 season.type으로 거른다."""
    return date(end_year - 1, 10, 1), date(end_year, 8, 31)
