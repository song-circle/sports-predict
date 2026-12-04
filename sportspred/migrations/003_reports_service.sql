-- 생성형 AI 분석 리포트, 서비스 운영(회원·구독·결제·이용) 표.

-- 리포트: 예측 하나 × 언어 하나. 수치는 facts(예측 기록에서 뽑은 값)에만 있고, 본문은 그 값을 자리표시자로 참조한다.
CREATE TABLE report (
    id            bigserial PRIMARY KEY,
    prediction_id bigint NOT NULL REFERENCES prediction,
    lang          text NOT NULL,                 -- ko, en, ja ...
    generator     text NOT NULL,                 -- 'llm:claude-opus-5-5' 또는 'template'
    facts         jsonb NOT NULL,                -- 리포트에 쓸 수 있는 수치 전부(출처: prediction.probs·features)
    draft         jsonb NOT NULL,                -- LLM이 쓴 원문(자리표시자 포함)
    rendered      text NOT NULL,                 -- 자리표시자를 facts 값으로 바꾼 최종 본문
    validation    jsonb NOT NULL,                -- 검증 결과(숫자 직접 작성 여부, 모르는 키 등)
    status        text NOT NULL CHECK (status IN ('published', 'rejected')),
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (prediction_id, lang, generator)
);

CREATE TABLE plan (
    code         text PRIMARY KEY,
    name         text NOT NULL,
    price_krw    integer NOT NULL,
    period_days  integer NOT NULL DEFAULT 30,
    sports       text[] NOT NULL,
    report_quota integer                         -- 월 리포트 열람 한도(NULL = 무제한)
);

CREATE TABLE member (
    id          bigserial PRIMARY KEY,
    email       text NOT NULL UNIQUE,
    name        text NOT NULL,
    locale      text NOT NULL DEFAULT 'ko',
    status      text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'withdrawn')),
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE subscription (
    id          bigserial PRIMARY KEY,
    member_id   bigint NOT NULL REFERENCES member,
    plan_code   text NOT NULL REFERENCES plan,
    status      text NOT NULL CHECK (status IN ('active', 'past_due', 'cancelled', 'expired')),
    started_at  timestamptz NOT NULL,
    ends_at     timestamptz NOT NULL,
    cancelled_at timestamptz
);
CREATE INDEX subscription_member ON subscription (member_id);

CREATE TABLE payment (
    id              bigserial PRIMARY KEY,
    member_id       bigint NOT NULL REFERENCES member,
    subscription_id bigint REFERENCES subscription,
    amount          integer NOT NULL,
    currency        text NOT NULL DEFAULT 'KRW',
    status          text NOT NULL CHECK (status IN ('paid', 'failed', 'refunded')),
    pg              text NOT NULL,                -- 결제대행사(toss, kakaopay ...)
    pg_tx_id        text NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (pg, pg_tx_id)
);

-- 이용 기록(예측·리포트 열람). 구독 한도 계산과 서비스 통계에 쓴다.
CREATE TABLE usage_event (
    id         bigserial PRIMARY KEY,
    member_id  bigint NOT NULL REFERENCES member,
    kind       text NOT NULL CHECK (kind IN ('view_prediction', 'view_report', 'login', 'api_call')),
    ref_id     bigint,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX usage_event_time ON usage_event (created_at);
