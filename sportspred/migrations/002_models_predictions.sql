-- 예측 모델·백테스트·실전 예측 기록·검증.

-- 모델 버전. 같은 이름이라도 변수·파라미터가 바뀌면 version을 올린다(개선 이력).
CREATE TABLE model (
    id           bigserial PRIMARY KEY,
    sport        text NOT NULL REFERENCES sport,
    name         text NOT NULL,
    version      integer NOT NULL,
    algorithm    text NOT NULL,
    features     text[] NOT NULL DEFAULT '{}',
    params       jsonb NOT NULL DEFAULT '{}',
    notes        text,
    git_commit   text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (sport, name, version)
);

-- 백테스트 한 번 = 시간순으로 앞 시즌들로 학습하고 다음 시즌을 맞혀 보는 걸 여러 번(walk-forward).
CREATE TABLE backtest_run (
    id          bigserial PRIMARY KEY,
    model_id    bigint NOT NULL REFERENCES model,
    scope       text NOT NULL,          -- 리그 코드 목록 등
    test_from   date NOT NULL,
    test_to     date NOT NULL,
    n_matches   integer NOT NULL,
    metrics     jsonb NOT NULL,         -- accuracy, brier, log_loss, ece, rps ...
    calibration jsonb NOT NULL,         -- 구간별 예측 평균 vs 실제 비율
    by_season   jsonb NOT NULL,
    baselines   jsonb NOT NULL,         -- 같은 경기에 대한 기준선(시장 배당, 홈 승률 등) 지표
    created_at  timestamptz NOT NULL DEFAULT now(),
    git_commit  text
);

CREATE TABLE backtest_prediction (
    run_id   bigint NOT NULL REFERENCES backtest_run ON DELETE CASCADE,
    match_id bigint NOT NULL REFERENCES match ON DELETE CASCADE,
    probs    jsonb NOT NULL,
    outcome  text NOT NULL,
    PRIMARY KEY (run_id, match_id)
);

-- 실전 예측. 경기 시작 전에만 넣을 수 있고, 넣은 뒤에는 고치거나 지울 수 없다(검증 이력 보존).
CREATE TABLE prediction (
    id             bigserial PRIMARY KEY,
    model_id       bigint NOT NULL REFERENCES model,
    match_id       bigint NOT NULL REFERENCES match,
    created_at     timestamptz NOT NULL DEFAULT now(),
    probs          jsonb NOT NULL,      -- {"home":0.47,"draw":0.27,"away":0.26}
    features       jsonb NOT NULL,      -- 예측에 쓴 변수 값(리포트의 유일한 수치 출처)
    features_as_of timestamptz NOT NULL,-- 이 시각 이전 데이터만 썼다
    UNIQUE (model_id, match_id)
);

CREATE FUNCTION prediction_guard() RETURNS trigger AS $$
DECLARE
    k timestamptz;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'prediction % is immutable (%)', OLD.id, TG_OP;
    END IF;
    NEW.created_at := now();          -- 시각은 DB가 찍는다(앞당겨 적을 수 없다)
    SELECT kickoff_at INTO k FROM match WHERE id = NEW.match_id;
    IF NEW.created_at >= k THEN
        RAISE EXCEPTION 'prediction after kickoff: match % kickoff % now %', NEW.match_id, k, NEW.created_at;
    END IF;
    IF NEW.features_as_of > NEW.created_at THEN
        RAISE EXCEPTION 'features_as_of % is in the future', NEW.features_as_of;
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER prediction_guard BEFORE INSERT OR UPDATE OR DELETE ON prediction
    FOR EACH ROW EXECUTE FUNCTION prediction_guard();

-- 경기가 끝난 뒤 채점.
CREATE TABLE prediction_result (
    prediction_id bigint PRIMARY KEY REFERENCES prediction,
    outcome       text NOT NULL,
    correct       boolean NOT NULL,
    brier         double precision NOT NULL,
    log_loss      double precision NOT NULL,
    settled_at    timestamptz NOT NULL DEFAULT now()
);

CREATE VIEW prediction_vs_result AS
SELECT p.id AS prediction_id, m.sport, mo.name AS model, mo.version, p.match_id, m.kickoff_at,
       th.name AS home, ta.name AS away, p.created_at AS predicted_at, p.probs,
       m.status, m.home_score, m.away_score, r.outcome, r.correct, r.brier, r.log_loss, r.settled_at
FROM prediction p
JOIN model mo ON mo.id = p.model_id
JOIN match m ON m.id = p.match_id
JOIN team th ON th.id = m.home_team_id
JOIN team ta ON ta.id = m.away_team_id
LEFT JOIN prediction_result r ON r.prediction_id = p.id;

-- 운영 알림(수집 실패, 데이터 누락, 채점 지연 등)
CREATE TABLE alert (
    id              bigserial PRIMARY KEY,
    kind            text NOT NULL,
    severity        text NOT NULL CHECK (severity IN ('critical', 'warning', 'info')),
    message         text NOT NULL,
    detail          jsonb NOT NULL DEFAULT '{}',
    dedupe_key      text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    acknowledged_at timestamptz
);
CREATE UNIQUE INDEX alert_open_dedupe ON alert (dedupe_key) WHERE acknowledged_at IS NULL;
