# 운영 매뉴얼

## 1. 설치

```bash
python -m pip install -r requirements.txt          # Python 3.12
cp .env.example .env                               # DATABASE_URL, ADMIN_PASSWORD 등
createdb sports                                    # PostgreSQL 16 이상
python -m sportspred migrate                       # 표 만들기(번호 순서로 한 번씩)
```

`.env` 항목

| 이름 | 뜻 |
|---|---|
| `DATABASE_URL` | PostgreSQL 접속 주소 |
| `TEST_DATABASE_URL` | 테스트용 DB(테스트가 스키마를 지우고 다시 만든다. 운영 DB를 넣지 말 것) |
| `ADMIN_USER`, `ADMIN_PASSWORD` | 관리자 화면 로그인 |
| `ANTHROPIC_API_KEY` | 생성형 AI 리포트(없으면 정해진 문장 틀). `REPORT_LLM=0`이면 키가 있어도 끈다 |
| `ALERT_WEBHOOK_URL` | 알림을 보낼 웹훅(슬랙 호환 `{"text": ...}`) |

## 2. 처음 데이터 넣기

```bash
python -m sportspred collect football --start 2014 --end 2026      # 5대 리그 시즌 CSV (몇 분)
python -m sportspred collect baseball --start 2023 --end 2026      # MLB, 경기마다 박스스코어(시즌당 약 10분)
python -m sportspred collect basketball --start 2022 --end 2026    # NBA, 시즌 시작 연도 기준(시즌당 약 8분)
python -m sportspred collect volleyball --start 2015 --end 2026    # V-리그 남녀(시즌당 약 1분)
python -m sportspred check                                         # 정합성 검사
```

수집은 몇 번을 다시 돌려도 같은 결과다(중복 제거·변경 감지). 끝난 경기의 박스스코어를 이미 받았으면 건너뛴다.

## 3. 모델 학습·검증

```bash
python -m sportspred backtest football            # 종목의 모든 모델을 시즌 단위 시간순으로 검증해 DB에 저장
python -m sportspred backtest baseball --dry      # 저장하지 않고 지표만 보기
python -m sportspred export-docs                  # docs/backtest-report.md, docs/prediction-log.md 갱신
```

**모델을 바꿀 때**: 변수나 파라미터를 바꾸면 그 모델의 `version`을 올린다(`models/registry.py` 또는 `features/<종목>.py`의 `MODELS`)
→ `backtest` → 관리자 화면 [모델]에서 이전 버전과 비교 → 나아졌을 때만 `primary=True`를 옮긴다. 이전 버전의 실전 기록은 그대로 남는다.

## 4. 자동 실행(스케줄러)

한 바퀴: `python -m sportspred daily` = 최근 결과·예정 경기 수집 → 검사 → 채점 → 예측 → 리포트 → 감시.
한 단계가 실패해도 다음 단계는 돈다. 경기 시작 전에 예측이 남도록 **하루 4번**(6시간마다) 돌린다.

Linux(cron)
```cron
0 */6 * * *  cd /srv/sports-predict && /usr/bin/python3 -m sportspred daily >> logs/daily.log 2>&1
```

Windows(작업 스케줄러)
```powershell
schtasks /Create /TN sportspred-daily /SC HOURLY /MO 6 /TR "cmd /c cd /d C:\srv\sports-predict && python -m sportspred daily >> logs\daily.log 2>&1"
```

축구 CSV는 보통 주 2회 갱신되고, 다음 라운드 일정(fixtures)은 경기 며칠 전에 올라온다. 그래서 축구 예측은 주말 경기 2~3일 전부터 생긴다.

## 5. 감시와 알림 대응

관리자 화면 [알림]에서 확인하고, 처리한 뒤 [확인]을 누른다(같은 문제는 확인 전까지 한 번만 알린다).

| 알림 | 먼저 볼 곳 | 흔한 원인과 조치 |
|---|---|---|
| ingest_failed | [수집·API] 작업 기록의 오류 | 공급업체 장애·429 → 다음 실행에서 자동 재시도. 응답 형식이 바뀌었으면 어댑터 수정 |
| ingest_stale | 스케줄러가 돌았는지 | 스케줄러 중지, DB 접속 실패 |
| ingest_hung | 실행 중 프로세스 | 네트워크 멈춤 → 프로세스 종료 후 재실행(작업 단위 트랜잭션이라 반쯤 들어간 데이터는 없다) |
| data_issue(result_missing) | [수집·API] 열린 문제 | 결과가 늦게 올라옴(자동 해결됨), 연기된 경기 → 공급업체 상태 확인 |
| data_issue(possible_duplicate) | 두 경기 ID | 같은 경기면 한쪽 `match_source`를 다른 경기로 옮기고 지운다 |
| data_issue(rejected) | 거부 사유 | 공급업체 자료 오류. 고쳐진 뒤 재수집 |
| prediction_missing | daily 로그 | 일정이 늦게 들어와 예측 전에 시작 → 실행 간격 줄이기 |
| settle_delayed | 경기 상태 | 결과 수집 실패 → 해당 종목 collect 재실행 |
| model_drift | [예측 vs 결과] 주별 추이 | 시즌 초·규정 변화·자료 이상. 재학습·변수 점검 후 새 버전 |

## 6. 생성형 AI 리포트

- `python -m sportspred report --langs ko,en,ja` : 경기 전 예측에 언어별 리포트를 만든다(daily에 포함).
- 모델: `claude-opus-5-5`, 거절 시 서버 쪽 대체 모델(`fallbacks: "default"`).
- LLM 원문에 숫자를 직접 쓰거나 없는 키를 쓰면 rejected로 남고, 한 번 다시 시도한 뒤에도 실패하면 정해진 문장 틀로 게시한다.
  rejected 비율은 관리자 화면 [리포트]에서 본다. 높아지면 프롬프트(`report.SYSTEM`)를 고친다.
- 리포트에 쓸 변수를 바꾸려면 `report.F`(종목별 키·형식·설명)만 고친다. 모델 변수에 없는 값은 넣을 수 없다.

## 7. 관리자 화면

```bash
python -m sportspred admin --port 8000        # http://127.0.0.1:8000 (ADMIN_USER / ADMIN_PASSWORD)
python -m sportspred seed-demo                # 시연용 가짜 회원·구독·결제(@example.com)
```

운영에서는 리버스 프록시(HTTPS) 뒤에 두고, 관리자 주소를 사내망·VPN으로 제한한다. 결제는 PG사 웹훅이 `payment`를 채우게 연결한다
(시연 데이터의 `pg_tx_id`는 `demo-`로 시작).

## 8. 백업·복구

```bash
pg_dump -Fc sports > backup/sports-$(date +%F).dump      # 매일
pg_restore -d sports_restore backup/sports-2026-12-04.dump
```

예측 기록(`prediction`)은 수정·삭제가 막혀 있어 검증 이력이 보존된다. 복구할 때도 덤프에서 그대로 되살린다.

## 9. 테스트

```bash
python -m pytest            # TEST_DATABASE_URL의 DB를 테스트마다 비우고 다시 만든다
```
