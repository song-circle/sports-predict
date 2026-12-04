"""배구: 한국배구연맹(KOVO) V-리그 공개 JSON (user-api.kovo.co.kr — kovo.co.kr 화면이 쓰는 주소, 키 없음).

- 시즌 일정·결과(세트 점수 포함): /stat/game-schedule?gcode=001&seasonCode=NNN (한 번에 한 시즌, 남녀 전부)
- 경기별 기록: /stat/game-schedule/{gnum}?gcode=001&seasonCode=NNN&leagueCode=201&gender=G
  → 팀·선수별 공격(시도·성공·범실·성공률), 블로킹, 서브(에이스·범실), 리시브, 디그, 범실
남자부(KOVO-M)·여자부(KOVO-W)를 별도 리그로 저장한다. 정규 리그(leagueCode 201)만 쓴다.
공식 공개 API가 아니므로 상용 서비스는 KOVO 데이터 제휴 또는 Genius Sports·Data Volley 계열 공급업체로 바꾼다(docs/vendors.md).
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Iterator
from zoneinfo import ZoneInfo

from sportspred.ingest.base import HttpClient, MatchRecord, PlayerLine

PROVIDER = "kovo"
PROVIDER_NAME = "KOVO V-League public JSON"
LICENCE = "비공식 공개 JSON(kovo.co.kr 화면용): 포트폴리오·연구 용도. 상용은 KOVO 데이터 제휴 또는 라이선스 공급업체."
BASE = "https://user-api.kovo.co.kr"
KST = ZoneInfo("Asia/Seoul")
GENDER = {"1": ("KOVO-M", "V-League Men"), "2": ("KOVO-W", "V-League Women")}

# 팀 기록 키 → 저장 이름
TEAM_KEYS = {
    "point": "points", "att": "attack_att", "ats": "attack_kill", "ate": "attack_err", "atf": "attack_blocked",
    "bs": "block_point", "bt": "block_att", "st": "serve_att", "ss": "serve_ace", "sf": "serve_err",
    "rt": "recv_att", "rs": "recv_good", "rf": "recv_err", "dt": "dig_att", "ds": "dig_ok",
    "sett": "set_att", "sets": "set_ok", "err": "errors",
}
PLAYER_KEYS = {"point": "pts", "att": "attack_att", "ats": "attack_kill", "ate": "attack_err", "bs": "block_point",
               "ss": "serve_ace", "rt": "recv_att", "rs": "recv_good", "position": "pos"}


def season_code(start_year: int) -> str:
    """2025(→2025-26 시즌) → '022'. 001 = 2005 시즌, 002 = 2005-06."""
    return f"{start_year - 2003:03d}"


def season_label(start_year: int) -> str:
    return f"{start_year}-{str(start_year + 1)[2:]}"


def status_of(g: dict) -> str:
    if g.get("hspoint") == 3 or g.get("aspoint") == 3:
        return "finished"
    return "scheduled"


def sets_of(g: dict) -> list[list[int]]:
    out = []
    for i in range(1, 6):
        h, a = g.get(f"hs{i}point") or 0, g.get(f"as{i}point") or 0
        if h or a:
            out.append([h, a])
    return out


def parse_game(g: dict, detail: dict | None, start_year: int) -> MatchRecord:
    status = status_of(g)
    code, name = GENDER[str(g["gender"])]
    t = g.get("gstime") or "19:00"
    kickoff = datetime.fromisoformat(f"{g['gdate']}T{t}").replace(tzinfo=KST)
    stats: dict[str, dict] = {"home": {}, "away": {}}
    players: list[PlayerLine] = []
    if status == "finished":
        sets = sets_of(g)
        stats["home"]["sets"] = [s[0] for s in sets]
        stats["away"]["sets"] = [s[1] for s in sets]
        stats["home"]["points_total"] = sum(s[0] for s in sets)
        stats["away"]["points_total"] = sum(s[1] for s in sets)
    if detail:
        side = {str(g["hcode"]): "home", str(g["acode"]): "away"}
        for row in detail.get("team", []):
            s = side.get(str(row.get("tcode")))
            if s:
                stats[s].update({v: row[k] for k, v in TEAM_KEYS.items() if row.get(k) is not None})
        for p in detail.get("player", []):
            if str(p.get("tcode")) not in side:
                continue
            # ynS1..5: 세트별 출전(-1 선발, 그 밖의 값은 교체·미출전)
            sets_started = sum(1 for i in range(1, 6) if str(p.get(f"ynS{i}")) == "-1")
            players.append(PlayerLine(f"kovo:{p['pcode']}", (p.get("pname") or "").strip(), str(p["tcode"]),
                                      started=sets_started > 0, minutes=float(sets_started),
                                      stats={v: p.get(k) for k, v in PLAYER_KEYS.items() if p.get(k) is not None}))
    return MatchRecord(
        sport="volleyball", league_code=code, league_name=name, country="KOR", season=season_label(start_year),
        external_id=f"{g['seasonCode']}:{g['leagueCode']}:{g['gender']}:{g['gnum']}", kickoff_at=kickoff,
        match_date=date.fromisoformat(g["gdate"]),
        home_external_id=str(g["hcode"]), home_name=g["hname"], away_external_id=str(g["acode"]), away_name=g["aname"],
        status=status, home_score=g["hspoint"] if status == "finished" else None,
        away_score=g["aspoint"] if status == "finished" else None,
        team_stats={k: v for k, v in stats.items() if v}, players=players,
    )


class KOVO:
    def __init__(self, http: HttpClient | None = None):
        self.http = http or HttpClient(min_interval=0.3)

    def schedule(self, start_year: int) -> list[dict]:
        r = self.http.get(f"{BASE}/stat/game-schedule", {"gcode": "001", "seasonCode": season_code(start_year), "size": 1000})
        return [g for g in r.json()["payload"]["content"] if g.get("leagueCode") == "201" and str(g.get("gender")) in GENDER]

    def detail(self, g: dict) -> dict | None:
        r = self.http.get(f"{BASE}/stat/game-schedule/{g['gnum']}",
                          {"gcode": "001", "seasonCode": g["seasonCode"], "leagueCode": g["leagueCode"], "gender": g["gender"]})
        return r.json().get("payload")

    def records(self, start_year: int, skip: set[str] = frozenset(), since: date | None = None,
                until: date | None = None) -> Iterator[MatchRecord]:
        for g in self.schedule(start_year):
            d = date.fromisoformat(g["gdate"])
            if (since and d < since) or (until and d > until):
                continue
            ext = f"{g['seasonCode']}:{g['leagueCode']}:{g['gender']}:{g['gnum']}"
            if status_of(g) == "finished" and ext in skip:
                continue
            detail = self.detail(g) if status_of(g) == "finished" else None
            yield parse_game(g, detail, start_year)
