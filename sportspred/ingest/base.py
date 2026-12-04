"""수집 공통: 공급업체 어댑터가 돌려준 표준 레코드를 검증하고 DB에 넣는다(중복 제거·변경 감지·작업 기록).

어댑터는 공급업체 형식을 몰라도 되는 `MatchRecord`만 만든다. 공급업체를 바꿔도 이 아래는 그대로다.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterable

import psycopg
import requests

USER_AGENT = "sportspred/0.1 (portfolio data collector)"


@dataclass
class PlayerLine:
    external_id: str
    name: str
    team_external_id: str
    started: bool | None = None
    minutes: float | None = None
    stats: dict[str, Any] = field(default_factory=dict)


@dataclass
class EventRecord:
    seq: int
    type: str
    clock: str | None = None
    team_external_id: str | None = None
    player_external_id: str | None = None
    player_name: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class MatchRecord:
    sport: str
    league_code: str
    league_name: str
    country: str | None
    season: str
    external_id: str
    kickoff_at: datetime          # timezone-aware
    match_date: date              # 현지 날짜
    home_external_id: str
    home_name: str
    away_external_id: str
    away_name: str
    status: str                   # scheduled/live/finished/postponed/cancelled
    home_score: int | None = None
    away_score: int | None = None
    game_number: int = 1
    team_stats: dict[str, dict[str, Any]] = field(default_factory=dict)  # 'home'/'away' -> stats
    odds: list[tuple[str, str, str, str, float]] = field(default_factory=list)  # bookmaker, market, outcome, kind, price
    players: list[PlayerLine] = field(default_factory=list)
    events: list[EventRecord] = field(default_factory=list)

    def result(self) -> str | None:
        if self.status != "finished" or self.home_score is None or self.away_score is None:
            return None
        if self.home_score > self.away_score:
            return "home"
        if self.home_score < self.away_score:
            return "away"
        return "draw"

    def payload_hash(self) -> str:
        body = {k: v for k, v in self.__dict__.items() if k not in ("players", "events")}
        body["players"] = [p.__dict__ for p in self.players]
        body["events"] = [e.__dict__ for e in self.events]
        raw = json.dumps(body, sort_keys=True, default=str, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class Rejected(ValueError):
    """레코드가 기본 규칙(정합성)을 어겨 저장하지 않음."""


DRAWLESS = {"basketball", "baseball", "volleyball"}


def validate(rec: MatchRecord) -> None:
    if rec.home_external_id == rec.away_external_id or rec.home_name == rec.away_name:
        raise Rejected("home and away are the same team")
    if rec.kickoff_at.tzinfo is None:
        raise Rejected("kickoff_at has no timezone")
    if rec.status == "finished":
        if rec.home_score is None or rec.away_score is None:
            raise Rejected("finished without score")
        if rec.home_score < 0 or rec.away_score < 0:
            raise Rejected("negative score")
        if rec.sport in DRAWLESS and rec.home_score == rec.away_score:
            raise Rejected(f"{rec.sport} match ended in a draw")
        if rec.sport == "volleyball" and sorted((rec.home_score, rec.away_score))[1] != 3:
            raise Rejected("volleyball winner must have 3 sets")
    for _bm, _mk, _oc, _kind, price in rec.odds:
        if price <= 1:
            raise Rejected(f"odds price {price} <= 1")


class HttpClient:
    """재시도와 요청 간격을 지키는 GET. 공급업체 장애는 예외로 올라가 작업 기록에 남는다."""

    def __init__(self, min_interval: float = 0.3, retries: int = 3, timeout: float = 30, headers: dict | None = None):
        self.min_interval = min_interval
        self.retries = retries
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        if headers:
            self.session.headers.update(headers)
        self._last = 0.0
        self.requests = 0

    def get(self, url: str, params: dict | None = None) -> requests.Response:
        err: Exception | None = None
        for attempt in range(self.retries):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                self.requests += 1
                r = self.session.get(url, params=params, timeout=self.timeout)
                if r.status_code == 429 or r.status_code >= 500:
                    raise requests.HTTPError(f"{r.status_code} from {url}")
                r.raise_for_status()
                return r
            except requests.RequestException as e:
                err = e
                time.sleep(2 ** attempt)
        raise RuntimeError(f"GET {url} failed after {self.retries} tries: {err}")


class IngestRun:
    """수집 작업 하나. `with IngestRun(conn, provider, job) as run:` 안에서 run.save(rec)."""

    def __init__(self, conn: psycopg.Connection, provider: str, job: str):
        self.conn = conn
        self.provider = provider
        self.job = job
        self.counts = {"fetched": 0, "inserted": 0, "updated": 0, "unchanged": 0, "rejected": 0}
        self.id: int | None = None

    def __enter__(self) -> "IngestRun":
        self.id = self.conn.execute(
            "INSERT INTO ingest_run (provider, job) VALUES (%s, %s) RETURNING id", (self.provider, self.job)
        ).fetchone()["id"]
        self.conn.commit()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc is not None:
            self.conn.rollback()
            status, error = "failed", f"{exc_type.__name__}: {exc}"
        else:
            self.conn.commit()
            status = "partial" if self.counts["rejected"] else "ok"
            error = None
        self.conn.execute(
            """UPDATE ingest_run SET finished_at = now(), status = %s, error = %s,
               fetched = %s, inserted = %s, updated = %s, unchanged = %s, rejected = %s WHERE id = %s""",
            (status, error, *[self.counts[k] for k in ("fetched", "inserted", "updated", "unchanged", "rejected")], self.id),
        )
        self.conn.commit()
        return False

    def issue(self, severity: str, kind: str, detail: dict, match_id: int | None = None) -> None:
        self.conn.execute(
            "INSERT INTO data_issue (run_id, severity, kind, match_id, detail) VALUES (%s, %s, %s, %s, %s)",
            (self.id, severity, kind, match_id, json.dumps(detail, ensure_ascii=False, default=str)),
        )

    def save_all(self, records: Iterable[MatchRecord]) -> None:
        for rec in records:
            self.save(rec)

    def save(self, rec: MatchRecord) -> int | None:
        self.counts["fetched"] += 1
        try:
            validate(rec)
        except Rejected as e:
            self.counts["rejected"] += 1
            self.issue("error", "rejected", {"external_id": rec.external_id, "reason": str(e)})
            return None
        state, match_id = upsert_match(self.conn, self.provider, rec)
        self.counts[state] += 1
        return match_id


# ---------------------------------------------------------------- 저장

def ensure_provider(conn: psycopg.Connection, code: str, name: str, licence_note: str) -> None:
    conn.execute(
        "INSERT INTO provider (code, name, licence_note) VALUES (%s, %s, %s) ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name, licence_note = EXCLUDED.licence_note",
        (code, name, licence_note),
    )


def _league_season(conn, rec: MatchRecord) -> tuple[int, int]:
    league_id = conn.execute(
        """INSERT INTO league (sport, code, name, country) VALUES (%s, %s, %s, %s)
           ON CONFLICT (sport, code) DO UPDATE SET name = EXCLUDED.name RETURNING id""",
        (rec.sport, rec.league_code, rec.league_name, rec.country),
    ).fetchone()["id"]
    season_id = conn.execute(
        "INSERT INTO season (league_id, label) VALUES (%s, %s) ON CONFLICT (league_id, label) DO UPDATE SET label = EXCLUDED.label RETURNING id",
        (league_id, rec.season),
    ).fetchone()["id"]
    return league_id, season_id


def team_id(conn, provider: str, sport: str, external_id: str, name: str, as_of: date | None = None) -> int:
    row = conn.execute("SELECT team_id FROM team_alias WHERE provider = %s AND external_id = %s", (provider, external_id)).fetchone()
    if row:
        if as_of is not None:
            # 더 최근 경기에서 다른 이름이 오면 표시 이름을 바꾼다(같은 이름의 다른 팀이 있으면 그대로 둔다)
            conn.execute(
                """UPDATE team t SET name = %s, name_as_of = %s WHERE t.id = %s AND (t.name_as_of IS NULL OR t.name_as_of < %s)
                   AND NOT EXISTS (SELECT 1 FROM team o WHERE o.sport = t.sport AND o.name = %s AND o.id <> t.id)""",
                (name, as_of, row["team_id"], as_of, name))
        return row["team_id"]
    tid = conn.execute(
        """INSERT INTO team (sport, name, name_as_of) VALUES (%s, %s, %s)
           ON CONFLICT (sport, name) DO UPDATE SET name = EXCLUDED.name RETURNING id""",
        (sport, name, as_of),
    ).fetchone()["id"]
    conn.execute("INSERT INTO team_alias (provider, external_id, team_id) VALUES (%s, %s, %s)", (provider, external_id, tid))
    return tid


def player_id(conn, provider: str, sport: str, external_id: str, name: str) -> int:
    row = conn.execute("SELECT player_id FROM player_alias WHERE provider = %s AND external_id = %s", (provider, external_id)).fetchone()
    if row:
        return row["player_id"]
    pid = conn.execute("INSERT INTO player (sport, name) VALUES (%s, %s) RETURNING id", (sport, name)).fetchone()["id"]
    conn.execute("INSERT INTO player_alias (provider, external_id, player_id) VALUES (%s, %s, %s)", (provider, external_id, pid))
    return pid


def upsert_match(conn, provider: str, rec: MatchRecord) -> tuple[str, int]:
    """('inserted'|'updated'|'unchanged', match_id). 같은 공급업체 ID → 같은 경기,
    처음 보는 ID라도 (리그, 날짜, 홈, 원정, 몇 번째 경기)가 같으면 같은 경기로 묶는다."""
    h = rec.payload_hash()
    src = conn.execute("SELECT match_id, payload_hash FROM match_source WHERE provider = %s AND external_id = %s",
                       (provider, rec.external_id)).fetchone()
    if src and src["payload_hash"] == h:
        conn.execute("UPDATE match_source SET last_seen = now() WHERE provider = %s AND external_id = %s", (provider, rec.external_id))
        return "unchanged", src["match_id"]

    league_id, season_id = _league_season(conn, rec)
    home = team_id(conn, provider, rec.sport, rec.home_external_id, rec.home_name, rec.match_date)
    away = team_id(conn, provider, rec.sport, rec.away_external_id, rec.away_name, rec.match_date)
    values = dict(kickoff_at=rec.kickoff_at, status=rec.status, home_score=rec.home_score, away_score=rec.away_score, result=rec.result())

    match_id = src["match_id"] if src else None
    if match_id is None:
        row = conn.execute(
            "SELECT id FROM match WHERE league_id = %s AND match_date = %s AND home_team_id = %s AND away_team_id = %s AND game_number = %s",
            (league_id, rec.match_date, home, away, rec.game_number),
        ).fetchone()
        match_id = row["id"] if row else None

    if match_id is None:
        match_id = conn.execute(
            """INSERT INTO match (sport, league_id, season_id, kickoff_at, match_date, game_number, home_team_id, away_team_id,
                                  status, home_score, away_score, result)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (rec.sport, league_id, season_id, values["kickoff_at"], rec.match_date, rec.game_number, home, away,
             values["status"], values["home_score"], values["away_score"], values["result"]),
        ).fetchone()["id"]
        state = "inserted"
    else:
        cur = conn.execute("SELECT status FROM match WHERE id = %s", (match_id,)).fetchone()
        if cur["status"] == "finished" and rec.status in ("scheduled", "live"):
            # 늦게 갱신되는 일정 파일이 끝난 경기를 '예정'으로 되돌리지 못하게 한다(결과는 지우지 않는다)
            conn.execute(
                """INSERT INTO data_issue (severity, kind, match_id, detail) VALUES ('warning', 'status_regression', %s, %s)""",
                (match_id, json.dumps({"provider": provider, "external_id": rec.external_id, "incoming": rec.status})))
            conn.execute(
                """INSERT INTO match_source (provider, external_id, match_id, payload_hash) VALUES (%s, %s, %s, %s)
                   ON CONFLICT (provider, external_id) DO UPDATE SET payload_hash = EXCLUDED.payload_hash, last_seen = now()""",
                (provider, rec.external_id, match_id, h))
            return "unchanged", match_id
        conn.execute(
            "UPDATE match SET kickoff_at = %s, match_date = %s, status = %s, home_score = %s, away_score = %s, result = %s, updated_at = now() WHERE id = %s",
            (values["kickoff_at"], rec.match_date, values["status"], values["home_score"], values["away_score"], values["result"], match_id),
        )
        state = "updated"

    conn.execute(
        """INSERT INTO match_source (provider, external_id, match_id, payload_hash) VALUES (%s, %s, %s, %s)
           ON CONFLICT (provider, external_id) DO UPDATE SET payload_hash = EXCLUDED.payload_hash, last_seen = now(), match_id = EXCLUDED.match_id""",
        (provider, rec.external_id, match_id, h),
    )
    for side, tid in (("home", home), ("away", away)):
        stats = rec.team_stats.get(side)
        if stats:
            conn.execute(
                """INSERT INTO team_match_stat (match_id, team_id, provider, stats) VALUES (%s, %s, %s, %s)
                   ON CONFLICT (match_id, team_id) DO UPDATE SET stats = EXCLUDED.stats, provider = EXCLUDED.provider""",
                (match_id, tid, provider, json.dumps(stats)),
            )
    for bookmaker, market, outcome, kind, price in rec.odds:
        conn.execute(
            """INSERT INTO odds (match_id, provider, bookmaker, market, outcome, kind, price) VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (match_id, bookmaker, market, outcome, kind) DO UPDATE SET price = EXCLUDED.price""",
            (match_id, provider, bookmaker, market, outcome, kind, price),
        )
    teams = {rec.home_external_id: home, rec.away_external_id: away}
    for p in rec.players:
        pid = player_id(conn, provider, rec.sport, p.external_id, p.name)
        conn.execute(
            """INSERT INTO player_match (match_id, player_id, team_id, started, minutes, stats) VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (match_id, player_id) DO UPDATE SET started = EXCLUDED.started, minutes = EXCLUDED.minutes, stats = EXCLUDED.stats""",
            (match_id, pid, teams[p.team_external_id], p.started, p.minutes, json.dumps(p.stats)),
        )
    for e in rec.events:
        pid = player_id(conn, provider, rec.sport, e.player_external_id, e.player_name or e.player_external_id) if e.player_external_id else None
        conn.execute(
            """INSERT INTO match_event (match_id, provider, seq, clock, type, team_id, player_id, detail) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (match_id, provider, seq) DO UPDATE SET clock = EXCLUDED.clock, type = EXCLUDED.type, detail = EXCLUDED.detail""",
            (match_id, provider, e.seq, e.clock, e.type, teams.get(e.team_external_id), pid, json.dumps(e.detail)),
        )
    return state, match_id
