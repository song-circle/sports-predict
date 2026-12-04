"""축구: football-data.co.uk CSV (유럽 리그 결과·경기 기록·배당, 키 없음).

- 시즌 파일 https://www.football-data.co.uk/mmz4281/{2324}/{E0}.csv — 끝난 경기(현재 시즌은 매주 갱신)
- 일정 파일 https://www.football-data.co.uk/fixtures.csv — 다가오는 경기(모든 리그)
포트폴리오·연구용 무료 자료다. 상용 서비스에서는 docs/vendors.md의 라이선스 있는 공급업체 어댑터로 바꾼다.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, time
from typing import Iterator
from zoneinfo import ZoneInfo

from sportspred.ingest.base import HttpClient, MatchRecord

PROVIDER = "football_data_uk"
PROVIDER_NAME = "football-data.co.uk"
LICENCE = "무료 CSV, 개인·연구용. 상용 재배포 전 사이트 약관 확인 필요(포트폴리오 기본 소스)."
BASE = "https://www.football-data.co.uk"

LEAGUES = {
    "E0": ("Premier League", "England", "Europe/London"),
    "E1": ("Championship", "England", "Europe/London"),
    "SP1": ("La Liga", "Spain", "Europe/Madrid"),
    "D1": ("Bundesliga", "Germany", "Europe/Berlin"),
    "I1": ("Serie A", "Italy", "Europe/Rome"),
    "F1": ("Ligue 1", "France", "Europe/Paris"),
}
# CSV의 Time은 영국 시각이다(사이트 설명). 시각이 없는 옛 시즌은 현지 15:00으로 둔다.
CSV_TZ = ZoneInfo("Europe/London")

STAT_COLS = {
    "shots": ("HS", "AS"), "shots_on_target": ("HST", "AST"), "fouls": ("HF", "AF"), "corners": ("HC", "AC"),
    "yellow": ("HY", "AY"), "red": ("HR", "AR"), "ht_goals": ("HTHG", "HTAG"),
}
# (bookmaker, kind, [home, draw, away] 열 후보 — 앞의 것이 있으면 그것)
ODDS_COLS = [
    ("market_avg", "pre", [("AvgH", "AvgD", "AvgA"), ("BbAvH", "BbAvD", "BbAvA")]),
    ("market_avg", "close", [("AvgCH", "AvgCD", "AvgCA")]),
    ("pinnacle", "pre", [("PSH", "PSD", "PSA")]),
    ("pinnacle", "close", [("PSCH", "PSCD", "PSCA")]),
]


def season_code(start_year: int) -> str:
    """2023 → '2324'"""
    return f"{start_year % 100:02d}{(start_year + 1) % 100:02d}"


def season_label(code: str) -> str:
    """'2324' → '2023-24'"""
    return f"20{code[:2]}-{code[2:]}"


def _num(v: str | None) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


def _int(v: str | None) -> int | None:
    f = _num(v)
    return None if f is None else int(f)


def _date(s: str):
    for fmt in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            continue
    raise ValueError(f"bad date {s!r}")


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("cannot decode CSV")


def parse_csv(text: str, season: str | None = None) -> Iterator[MatchRecord]:
    """season: '2324'. None이면(일정 파일) 경기 날짜로 시즌을 정한다(7월 이후 = 그해 시작 시즌)."""
    for row in csv.DictReader(io.StringIO(text)):
        div = (row.get("Div") or "").strip()
        if div not in LEAGUES or not row.get("HomeTeam") or not row.get("Date"):
            continue
        name, country, local_tz = LEAGUES[div]
        d = _date(row["Date"])
        t = (row.get("Time") or "").strip()
        if t:
            kickoff = datetime.combine(d, time.fromisoformat(t), CSV_TZ)
        else:
            kickoff = datetime.combine(d, time(15, 0), ZoneInfo(local_tz))
        code = season or season_code(d.year if d.month >= 7 else d.year - 1)
        hg, ag = _int(row.get("FTHG")), _int(row.get("FTAG"))
        finished = hg is not None and ag is not None
        home, away = row["HomeTeam"].strip(), row["AwayTeam"].strip()
        stats = {"home": {}, "away": {}}
        for key, (hc, ac) in STAT_COLS.items():
            hv, av = _int(row.get(hc)), _int(row.get(ac))
            if hv is not None:
                stats["home"][key] = hv
            if av is not None:
                stats["away"][key] = av
        odds = []
        for bookmaker, kind, candidates in ODDS_COLS:
            for cols in candidates:
                prices = [_num(row.get(c)) for c in cols]
                if all(p is not None and p > 1 for p in prices):
                    odds += [(bookmaker, "1x2", oc, kind, p) for oc, p in zip(("home", "draw", "away"), prices)]
                    break
        yield MatchRecord(
            sport="football", league_code=div, league_name=name, country=country, season=season_label(code),
            external_id=f"{div}:{d.isoformat()}:{home}:{away}", kickoff_at=kickoff, match_date=d,
            home_external_id=home, home_name=home, away_external_id=away, away_name=away,
            status="finished" if finished else "scheduled", home_score=hg, away_score=ag,
            team_stats={k: v for k, v in stats.items() if v} if finished else {}, odds=odds,
        )


class FootballUK:
    def __init__(self, http: HttpClient | None = None):
        self.http = http or HttpClient(min_interval=1.0, headers={"User-Agent": "Mozilla/5.0 (sportspred portfolio)"})

    def season(self, league: str, code: str) -> list[MatchRecord]:
        r = self.http.get(f"{BASE}/mmz4281/{code}/{league}.csv")
        return list(parse_csv(_decode(r.content), code))

    def fixtures(self, leagues: list[str] | None = None) -> list[MatchRecord]:
        r = self.http.get(f"{BASE}/fixtures.csv")
        return [m for m in parse_csv(_decode(r.content)) if leagues is None or m.league_code in leagues]
