-- 종목 공통 경기 데이터. 종목별로 다른 기록은 jsonb(stats)에 넣고, 공통 열만 정규화한다.

CREATE TABLE sport (
    code     text PRIMARY KEY,
    name_ko  text NOT NULL,
    outcomes text[] NOT NULL          -- 예측 대상 결과. 축구만 무승부가 있다.
);
INSERT INTO sport VALUES
    ('football',   '축구', '{home,draw,away}'),
    ('basketball', '농구', '{home,away}'),
    ('baseball',   '야구', '{home,away}'),
    ('volleyball', '배구', '{home,away}');

-- 데이터 공급업체. 상용 공급업체로 바꿔도 provider 행과 어댑터만 추가하면 된다.
CREATE TABLE provider (
    code         text PRIMARY KEY,
    name         text NOT NULL,
    licence_note text
);

CREATE TABLE league (
    id      bigserial PRIMARY KEY,
    sport   text NOT NULL REFERENCES sport,
    code    text NOT NULL,
    name    text NOT NULL,
    country text,
    UNIQUE (sport, code)
);

CREATE TABLE season (
    id        bigserial PRIMARY KEY,
    league_id bigint NOT NULL REFERENCES league,
    label     text NOT NULL,           -- '2023-24' 또는 '2024'
    UNIQUE (league_id, label)
);

CREATE TABLE team (
    id    bigserial PRIMARY KEY,
    sport text NOT NULL REFERENCES sport,
    name  text NOT NULL,
    UNIQUE (sport, name)
);

-- 공급업체마다 다른 팀 ID·이름을 한 팀으로 묶는다(중복 제거의 기준).
CREATE TABLE team_alias (
    provider    text NOT NULL REFERENCES provider,
    external_id text NOT NULL,
    team_id     bigint NOT NULL REFERENCES team,
    PRIMARY KEY (provider, external_id)
);

CREATE TABLE match (
    id           bigserial PRIMARY KEY,
    sport        text NOT NULL REFERENCES sport,
    league_id    bigint NOT NULL REFERENCES league,
    season_id    bigint NOT NULL REFERENCES season,
    kickoff_at   timestamptz NOT NULL,
    match_date   date NOT NULL,        -- 현지 날짜. 중복 판정 키의 일부
    game_number  smallint NOT NULL DEFAULT 1,  -- 야구 더블헤더
    home_team_id bigint NOT NULL REFERENCES team,
    away_team_id bigint NOT NULL REFERENCES team,
    status       text NOT NULL DEFAULT 'scheduled'
                 CHECK (status IN ('scheduled', 'live', 'finished', 'postponed', 'cancelled')),
    home_score   integer CHECK (home_score >= 0),
    away_score   integer CHECK (away_score >= 0),
    result       text CHECK (result IN ('home', 'draw', 'away')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    CHECK (home_team_id <> away_team_id),
    CHECK (status <> 'finished' OR (home_score IS NOT NULL AND away_score IS NOT NULL AND result IS NOT NULL)),
    UNIQUE (league_id, match_date, home_team_id, away_team_id, game_number)
);
CREATE INDEX match_kickoff ON match (sport, kickoff_at);
CREATE INDEX match_home ON match (home_team_id, kickoff_at);
CREATE INDEX match_away ON match (away_team_id, kickoff_at);

-- 어느 공급업체의 어떤 ID가 이 경기인지. 같은 경기를 두 곳에서 받아도 match는 하나.
CREATE TABLE match_source (
    provider     text NOT NULL REFERENCES provider,
    external_id  text NOT NULL,
    match_id     bigint NOT NULL REFERENCES match ON DELETE CASCADE,
    payload_hash text NOT NULL,
    first_seen   timestamptz NOT NULL DEFAULT now(),
    last_seen    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (provider, external_id)
);

-- 팀별 경기 기록(슈팅·리바운드·안타·블로킹 등 종목마다 다른 키)
CREATE TABLE team_match_stat (
    match_id bigint NOT NULL REFERENCES match ON DELETE CASCADE,
    team_id  bigint NOT NULL REFERENCES team,
    provider text NOT NULL REFERENCES provider,
    stats    jsonb NOT NULL,
    PRIMARY KEY (match_id, team_id)
);

CREATE TABLE player (
    id    bigserial PRIMARY KEY,
    sport text NOT NULL REFERENCES sport,
    name  text NOT NULL
);

CREATE TABLE player_alias (
    provider    text NOT NULL REFERENCES provider,
    external_id text NOT NULL,
    player_id   bigint NOT NULL REFERENCES player,
    PRIMARY KEY (provider, external_id)
);

CREATE TABLE player_match (
    match_id  bigint NOT NULL REFERENCES match ON DELETE CASCADE,
    player_id bigint NOT NULL REFERENCES player,
    team_id   bigint NOT NULL REFERENCES team,
    started   boolean,
    minutes   numeric,
    stats     jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (match_id, player_id)
);

-- 부상·결장. 받은 시각(fetched_at)을 남겨야 예측 시점에 알 수 있던 정보만 쓸 수 있다.
CREATE TABLE injury (
    id          bigserial PRIMARY KEY,
    provider    text NOT NULL REFERENCES provider,
    team_id     bigint NOT NULL REFERENCES team,
    player_id   bigint REFERENCES player,
    match_id    bigint REFERENCES match ON DELETE CASCADE,
    status      text NOT NULL,         -- out, doubtful, suspended ...
    reason      text,
    fetched_at  timestamptz NOT NULL,
    UNIQUE (provider, team_id, player_id, match_id, status)
);

CREATE TABLE match_event (
    match_id  bigint NOT NULL REFERENCES match ON DELETE CASCADE,
    provider  text NOT NULL REFERENCES provider,
    seq       integer NOT NULL,
    clock     text,                    -- '45+2', 'Q3 05:12', '7회초', '3세트 21:19'
    type      text NOT NULL,
    team_id   bigint REFERENCES team,
    player_id bigint REFERENCES player,
    detail    jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (match_id, provider, seq)
);

CREATE TABLE standing (
    season_id bigint NOT NULL REFERENCES season,
    team_id   bigint NOT NULL REFERENCES team,
    as_of     date NOT NULL,
    position  integer NOT NULL,
    played    integer NOT NULL,
    won       integer NOT NULL,
    drawn     integer NOT NULL DEFAULT 0,
    lost      integer NOT NULL,
    scored    integer NOT NULL,
    conceded  integer NOT NULL,
    points    numeric,
    PRIMARY KEY (season_id, team_id, as_of)
);

-- 배당은 예측 모델의 비교 기준(시장 확률)으로만 쓴다.
CREATE TABLE odds (
    match_id  bigint NOT NULL REFERENCES match ON DELETE CASCADE,
    provider  text NOT NULL REFERENCES provider,
    bookmaker text NOT NULL,
    market    text NOT NULL,           -- '1x2', 'moneyline'
    outcome   text NOT NULL,           -- home, draw, away
    kind      text NOT NULL CHECK (kind IN ('pre', 'close')),
    price     numeric NOT NULL CHECK (price > 1),
    PRIMARY KEY (match_id, bookmaker, market, outcome, kind)
);

-- 수집 작업 기록: 스케줄러가 남기고 모니터링이 읽는다.
CREATE TABLE ingest_run (
    id          bigserial PRIMARY KEY,
    provider    text NOT NULL REFERENCES provider,
    job         text NOT NULL,
    started_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    status      text NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'ok', 'partial', 'failed')),
    fetched     integer NOT NULL DEFAULT 0,
    inserted    integer NOT NULL DEFAULT 0,
    updated     integer NOT NULL DEFAULT 0,
    unchanged   integer NOT NULL DEFAULT 0,
    rejected    integer NOT NULL DEFAULT 0,
    error       text
);
CREATE INDEX ingest_run_job ON ingest_run (provider, job, started_at DESC);

-- 정합성 검사에서 나온 문제. 고치거나 확인하면 resolved_at을 채운다.
CREATE TABLE data_issue (
    id          bigserial PRIMARY KEY,
    run_id      bigint REFERENCES ingest_run,
    severity    text NOT NULL CHECK (severity IN ('error', 'warning')),
    kind        text NOT NULL,
    match_id    bigint REFERENCES match ON DELETE CASCADE,
    detail      jsonb NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz
);
