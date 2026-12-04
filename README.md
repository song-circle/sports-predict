# sports-predict

축구·농구·야구·배구 경기 데이터를 **자동으로 모으고**, 종목별 모델로 **경기 전 승률을 계산해 고칠 수 없게 저장**한 뒤,
경기가 끝나면 **실제 결과와 비교해 검증**하는 시스템입니다. 생성형 AI는 예측 수치를 설명하는 문장만 쓰고, 수치는 만들지 못하게 막았습니다.

| | |
|---|---|
| 언어·DB | Python 3.12, PostgreSQL |
| 모델 | scikit-learn(로지스틱 회귀·그래디언트 부스팅), 직접 구현한 Elo·포아송·FIP |
| 관리자 화면 | FastAPI + 서버 렌더링 |
| 리포트 | Claude API(구조화 출력) + 숫자 검증기 |

## 무엇을 하나

1. **수집** — 공급업체마다 어댑터 하나가 표준 레코드를 만들고, 검증·중복 제거·변경 감지·작업 기록은 공통 코드가 맡습니다.
   축구 5대 리그(2014-15~), MLB(2021~), NBA(2018-19~), V-리그 남녀부(2015-16~).
2. **정합성 검사·감시** — 결과 누락, 중복 의심, 리그 경기 수 불일치, 수집 실패·지연, 예측 누락, 채점 지연, 실전 성능 저하를 알림으로.
3. **종목별 모델** — 종목마다 독립된 변수·모델. 축구 홈/무/원정, 농구(효율·선수 결장), 야구(선발·불펜·타격), 배구(세트·공격·블로킹·서브·리시브).
4. **누수 없는 검증** — 경기 시작 시각 순서로 변수를 계산하고, 시즌 단위 시간순(walk-forward) 백테스트. 기준선(결과 비율·시장 배당)과 같은 경기에서 비교.
5. **실전 예측 장부** — 경기 전에만 저장, 저장 후 수정·삭제 불가(DB 트리거), 끝나면 자동 채점(Accuracy·Brier·Log Loss).
6. **AI 리포트** — 한국어·영어·일본어. LLM은 숫자 대신 `{{키}}`만 쓰고, 검증기가 직접 쓴 숫자를 찾으면 버립니다.
7. **관리자 화면** — 회원·구독·결제·이용, 수집·API 상태, 모델 실행, 예측·리포트, 예측 vs 결과, 알림, 서비스 통계.

## 백테스트 결과(요약)

<!-- results:start -->
| 종목 | 결과 | 대표 모델 | 검증 경기(시즌) | 정확도 | Brier | 기준선 Brier(결과 비율) | 시장 배당 Brier(같은 경기) |
|---|---|---|---:|---:|---:|---:|---:|
| 축구 | 홈/무/원정 | `logit_full` | 13,066 (8) | 52.8% | 0.5895 | 0.6506 | 0.5778 (모델 0.5895, 13,065경기) |
| 농구 | 승패 | `logit_full` | 7,565 (7) | 65.7% | 0.4297 | 0.4951 | 0.4179 (모델 0.4393, 4,838경기) |
| 야구 | 승패 | `logit_diff` | 9,718 (4) | 56.1% | 0.4878 | 0.4985 | - |
| 배구 | 승패 | `logit_full` | 1,927 (9) | 63.8% | 0.4432 | 0.4989 | - |

Brier는 결과 클래스 전체 합(낮을수록 좋음, 승패 종목은 0.5가 동전 던지기).
<!-- results:end -->

자세한 수치(시즌별·보정 표·시장 비교)는 [docs/backtest-report.md](docs/backtest-report.md), 실전 기록은 [docs/prediction-log.md](docs/prediction-log.md).

## 관리자 화면

| 대시보드 | 모델 비교·개선 이력 |
|---|---|
| ![대시보드](docs/img/admin-dashboard.png) | ![모델](docs/img/admin-models.png) |
| **경기 전 예측 기록** | **예측 상세·다국어 리포트** |
| ![예측](docs/img/admin-predictions.png) | ![예측 상세](docs/img/admin-prediction.png) |
| **수집·API 상태** | **알림** |
| ![수집](docs/img/admin-collection.png) | ![알림](docs/img/admin-alerts.png) |

회원·결제 화면의 데이터는 `seed-demo`로 만든 가짜 데이터입니다(@example.com).

## 문서

| 문서 | 내용 |
|---|---|
| [docs/architecture.md](docs/architecture.md) | 시스템 구조, DB 설계, 중복 제거·정합성 검사, 감시, 검증 원칙, LLM 역할 분리 |
| [docs/models.md](docs/models.md) | 종목별 모델 구조·로직·알고리즘 선정 근거 |
| [docs/variables.md](docs/variables.md) | 변수 정의서(종목별 변수의 뜻·계산·기간·기본값) |
| [docs/backtest-report.md](docs/backtest-report.md) | 백테스트 보고서(DB에서 자동 생성) |
| [docs/prediction-log.md](docs/prediction-log.md) | 실전 예측 vs 실제 결과 기록(자동 생성) |
| [docs/operations.md](docs/operations.md) | 운영 매뉴얼(설치, 스케줄러, 알림 대응, 모델 교체, 백업) |
| [docs/vendors.md](docs/vendors.md) | 데이터 공급업체 제안(시연용 출처와 상용 전환안) |

## 빠르게 실행

```bash
python -m pip install -r requirements.txt
cp .env.example .env                                   # DB 주소·관리자 암호
python -m sportspred migrate
python -m sportspred collect volleyball --start 2015 --end 2026   # 가장 빠른 종목(몇 분)
python -m sportspred backtest volleyball
python -m sportspred predict --sports volleyball
python -m sportspred report
python -m sportspred seed-demo                         # 관리자 화면 시연용 가짜 회원·결제
python -m sportspred admin                             # http://127.0.0.1:8000
python -m pytest
```

운영에서는 `python -m sportspred daily`를 6시간마다 돌립니다(수집 → 검사 → 채점 → 예측 → 리포트 → 감시).

## 데이터 출처

시연용으로 무료·공개 출처를 씁니다: football-data.co.uk, MLB Stats API, ESPN 공개 JSON, KOVO 홈페이지 JSON.
각 출처의 이용 조건과 상용 전환 시 라이선스 공급업체 제안은 [docs/vendors.md](docs/vendors.md)에 있습니다.
수집한 원자료는 저장소에 넣지 않습니다.
