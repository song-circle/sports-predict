# 시스템 구조

```
 공급업체 API ──▶ 어댑터(ingest/*.py) ──▶ 표준 레코드 MatchRecord
                                         │  검증(validate) ─ 거부 → data_issue
                                         ▼
                          upsert(중복 제거·변경 감지) ──▶ PostgreSQL ◀── 정합성 검사(quality.py)
                                         │                    │
                         작업 기록 ingest_run               감시(monitor.py) ─▶ alert ─▶ 웹훅
                                                              │
     features/<종목>.py (경기 전 정보만, 시각 순서로 한 번 훑기) ◀─┘
                 │
       ┌─────────┴──────────┐
       ▼                    ▼
  백테스트(시즌 단위        실전 예측(predict.py)
  walk-forward)            경기 전 저장·수정 불가 ─▶ 채점(settle) ─▶ 예측 vs 결과
       │                    │
  backtest_run           리포트(report.py): 수치 = 예측 기록, 문장 = LLM(자리표시자만)
       └────────┬───────────┘
                ▼
        관리자 화면(admin/app.py)
```

## 1. 수집

| 단계 | 하는 일 | 코드 |
|---|---|---|
| 받기 | 요청 간격·재시도(429·5xx)를 지키는 GET. 끝내 실패하면 예외 → 작업이 `failed`로 남는다 | `ingest/base.py: HttpClient` |
| 표준화 | 공급업체 형식 → `MatchRecord`(경기·팀 통계·선수 기록·이벤트·배당) | `ingest/<업체>.py` |
| 검증 | 같은 팀끼리, 시간대 없는 시각, 끝났는데 점수 없음, 음수 점수, 무승부 없는 종목의 무승부, 배구 승자 3세트 아님, 배당 ≤ 1 → 거부하고 `data_issue(rejected)` | `base.validate` |
| 중복 제거 | ① 공급업체 ID `match_source(provider, external_id)` ② 자연 키 `(리그, 현지 날짜, 홈, 원정, 경기 번호)`. 야구 더블헤더는 경기 번호로 구분 | `base.upsert_match` |
| 상태 역행 방지 | 이미 끝난 경기에 늦게 갱신된 '예정' 자료가 오면 결과를 지우지 않고 `data_issue(status_regression)`만 남긴다 | `base.upsert_match` |
| 변경 감지 | 레코드 해시(`payload_hash`)가 같으면 `unchanged`, 다르면 `updated`. 작업마다 받음·새로·변경·같음·거부 수를 남긴다 | `IngestRun` |
| 이름 통일 | 팀·선수는 `team_alias`·`player_alias`(공급업체 ID → 내부 ID) | `base.team_id/player_id` |

## 2. DB 설계(요약)

- **경기 축**: `sport` → `league` → `season` → `match`(시각은 UTC `timestamptz`, 현지 날짜 `match_date` 따로). 끝난 경기는 점수·결과가 반드시 있어야 한다(CHECK).
- **경기 세부**: `team_match_stat`(종목별 통계 jsonb), `player_match`(출전·선발·시간·기록), `match_event`(득점·교체 등), `odds`(북메이커·시장·경기 전/마감), `injury`(받은 시각 `fetched_at` 필수), `standing`.
- **운영**: `provider`(라이선스 메모), `ingest_run`(수집 작업), `data_issue`(문제 기록·해결 시각), `alert`(열린 알림은 `dedupe_key`로 하나만).
- **모델**: `model`(종목·이름·버전·변수·파라미터·커밋), `backtest_run`·`backtest_prediction`, `prediction`·`prediction_result`, 뷰 `prediction_vs_result`.
- **리포트·서비스**: `report`(예측 × 언어, facts·원문·최종본·검증 결과), `plan`·`member`·`subscription`·`payment`·`usage_event`.
- 마이그레이션은 `sportspred/migrations/NNN_*.sql`을 번호 순서로 한 번씩 적용(`schema_migrations`).

## 3. 정합성 검사·감시

`python -m sportspred check` (수집 뒤 매번)

| 검사 | 기준 |
|---|---|
| result_missing | 시작 36시간이 지났는데 아직 scheduled/live. 결과가 들어오면 자동 해결 |
| possible_duplicate | 같은 리그·같은 대진이 3일 안에 두 번(축구·배구). 다른 업체 ID로 들어온 같은 경기 의심 |
| round_robin_broken | 끝난 축구 시즌인데 팀별 경기 수가 다르거나 홈·원정 짝이 안 맞음 |

`python -m sportspred monitor` → `alert`

| 알림 | 조건 | 심각도 |
|---|---|---|
| ingest_failed | 24시간 안에 실패한 수집 작업 | critical |
| ingest_stale | 공급업체별 기준 시간(36~48시간) 동안 성공한 수집 없음 | warning |
| ingest_hung | 3시간 넘게 끝나지 않은 작업 | warning |
| data_issue | 열린 데이터 문제 | warning |
| prediction_missing | 지난 2일 동안 예측 없이 시작한 경기 | warning |
| settle_delayed | 경기 2일 뒤에도 채점 안 된 예측 | warning |
| model_drift | 최근 100경기 Brier가 백테스트보다 0.03 넘게 나쁨 | warning |

## 4. 예측 검증 원칙

- **누수 방지**: 변수는 경기를 시작 시각 순서로 한 번 훑으며, 같은 시각 경기들의 변수를 **모두 먼저 계산한 뒤** 결과로 상태를 갱신한다(`features/common.walk`). 테스트 `test_no_leak.py`가 "미래 경기 결과를 바꿔도 과거 경기 변수가 같다"를 확인한다.
- **시간순 분할**: 시즌 S를 맞힐 때는 S가 시작되기 전에 끝난 경기로만 학습한다. 무작위 분할은 쓰지 않는다. 첫 시즌은 변수가 쌓이는 기간(burn-in)이라 학습에서 뺀다.
- **기준선**: 같은 검증 경기에 대해 학습 기간 결과 비율(base_rate)과 경기 전 시장 배당(마진 제거)을 같이 채점한다.
- **실전 기록**: `prediction`은 경기 시작 전에만 넣을 수 있고 UPDATE·DELETE가 막혀 있다(트리거). 저장 시각은 DB가 찍는다. 같은 모델로 한 경기에 예측은 하나.
- **지표**: Accuracy, Brier(다중 클래스 합), Log Loss, ECE와 구간별 보정 표, 축구는 RPS(순서형)까지.
- **개선 이력**: 모델을 바꾸면 `version`을 올리고 백테스트를 다시 돌린다. 모든 실행이 커밋 해시와 함께 `backtest_run`에 남는다.

## 5. 예측 모델과 생성형 AI의 역할 분리

| | 예측 모델 | 생성형 AI(Claude) |
|---|---|---|
| 하는 일 | 확률 계산 | 확률·변수를 사람이 읽을 문장으로 설명 |
| 입력 | 경기 전 데이터 | `prediction.probs`·`features`에서 코드가 뽑은 facts 표뿐 |
| 수치 | 만든다 | **만들지 못한다**: 숫자 대신 `{{키}}` 자리표시자만 쓴다 |
| 검증 | 백테스트·실전 채점 | 원문에서 자리표시자를 뺀 나머지에 숫자·% 기호가 있거나 없는 키를 쓰면 거부 → 한 번 다시 시도 → 그래도 실패하면 정해진 문장 틀 |

게시된 리포트의 모든 숫자는 자리표시자를 facts 값으로 바꾼 것이라 예측 기록과 1:1로 맞는다(`tests/test_report.py`).

## 6. 자동화

`python -m sportspred daily` 한 번 = 최근 결과·예정 경기 수집(4종목) → 정합성 검사 → 채점 → 예측 → 리포트 → 감시.
한 단계가 실패해도 다음 단계는 돈다. 스케줄러 등록은 [운영 매뉴얼](operations.md).
