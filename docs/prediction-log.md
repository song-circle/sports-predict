# 실전 예측 vs 실제 결과

_자동 생성: `python -m sportspred export-docs` (2026-12-04 02:45 UTC)._

예측은 경기 시작 전에 DB에 저장되고 고칠 수 없다(저장 시각은 DB가 찍는다). 경기가 끝나면 `settle`이 채점한다.

| 종목 | 모델 | 예측 | 채점 | 정확도 | Brier | Log Loss | 기록 시작 |
|---|---|---:|---:|---:|---:|---:|---|
| 농구 | `logit_full` v1 | 23 | 0 | - | - | - | 2026-12-04 |
| 배구 | `logit_full` v1 | 12 | 0 | - | - | - | 2026-12-04 |

## 경기별(최근 300건)

| 경기 시각(UTC) | 종목 | 대진 | 예측 확률 | 예측 저장(UTC) | 점수 | 결과 | 판정 |
|---|---|---|---|---|---|---|---|
| 2026-12-11 02:00 | 농구 | Phoenix Suns vs Oklahoma City Thunder | away 49% / home 51% | 12-04 02:40 | scheduled |  |  |
| 2026-12-11 01:00 | 농구 | Milwaukee Bucks vs Toronto Raptors | away 64% / home 36% | 12-04 02:40 | scheduled |  |  |
| 2026-12-11 00:30 | 농구 | Brooklyn Nets vs New Orleans Pelicans | away 53% / home 47% | 12-04 02:40 | scheduled |  |  |
| 2026-12-11 00:30 | 농구 | Miami Heat vs Cleveland Cavaliers | away 27% / home 73% | 12-04 02:40 | scheduled |  |  |
| 2026-12-11 00:00 | 농구 | Charlotte Hornets vs New York Knicks | away 55% / home 45% | 12-04 02:40 | scheduled |  |  |
| 2026-12-11 00:00 | 농구 | Orlando Magic vs Chicago Bulls | away 28% / home 72% | 12-04 02:40 | scheduled |  |  |
| 2026-12-11 00:00 | 농구 | Washington Wizards vs Indiana Pacers | away 56% / home 44% | 12-04 02:40 | scheduled |  |  |
| 2026-12-10 10:00 | 배구 | 인천 대한항공 점보스 배구단 vs 서울 우리카드 한새 배구단 | away 45% / home 55% | 12-04 01:42 | scheduled |  |  |
| 2026-12-10 10:00 | 배구 | GS칼텍스서울Kixx vs 현대건설 힐스테이트 | away 23% / home 77% | 12-04 01:42 | scheduled |  |  |
| 2026-12-09 10:00 | 배구 | KGC인삼공사프로배구단 vs SOOP SOOPers | away 17% / home 83% | 12-04 01:42 | scheduled |  |  |
| 2026-12-09 10:00 | 배구 | 안산 OK저축은행 러시앤캐시 배구단 vs 대전 삼성화재 블루팡스 배구단 | away 51% / home 49% | 12-04 01:42 | scheduled |  |  |
| 2026-12-08 10:00 | 배구 | 흥국생명핑크스파이더스 vs IBK기업은행 알토스 배구단 | away 55% / home 45% | 12-04 01:42 | scheduled |  |  |
| 2026-12-08 10:00 | 배구 | 구미 KB손해보험스타즈 vs 수원 한국전력 빅스톰 | away 56% / home 44% | 12-04 01:42 | scheduled |  |  |
| 2026-12-08 01:00 | 농구 | Chicago Bulls vs Brooklyn Nets | away 39% / home 61% | 12-04 02:40 | scheduled |  |  |
| 2026-12-08 01:00 | 농구 | New Orleans Pelicans vs Golden State Warriors | away 41% / home 59% | 12-04 02:40 | scheduled |  |  |
| 2026-12-08 00:30 | 농구 | Toronto Raptors vs Charlotte Hornets | away 31% / home 69% | 12-04 02:40 | scheduled |  |  |
| 2026-12-08 00:00 | 농구 | Indiana Pacers vs Miami Heat | away 68% / home 32% | 12-04 02:40 | scheduled |  |  |
| 2026-12-07 02:00 | 농구 | Denver Nuggets vs Sacramento Kings | away 14% / home 86% | 12-04 02:40 | scheduled |  |  |
| 2026-12-07 00:00 | 농구 | Minnesota Timberwolves vs LA Clippers | away 24% / home 76% | 12-04 02:40 | scheduled |  |  |
| 2026-12-07 00:00 | 농구 | Oklahoma City Thunder vs Los Angeles Lakers | away 49% / home 51% | 12-04 02:40 | scheduled |  |  |
| 2026-12-06 23:00 | 농구 | Cleveland Cavaliers vs Orlando Magic | away 47% / home 53% | 12-04 02:40 | scheduled |  |  |
| 2026-12-06 23:00 | 농구 | New York Knicks vs Washington Wizards | away 24% / home 76% | 12-04 02:40 | scheduled |  |  |
| 2026-12-06 22:00 | 농구 | Utah Jazz vs Milwaukee Bucks | away 43% / home 57% | 12-04 02:40 | scheduled |  |  |
| 2026-12-06 20:30 | 농구 | Houston Rockets vs Phoenix Suns | away 19% / home 81% | 12-04 02:40 | scheduled |  |  |
| 2026-12-06 07:00 | 배구 | 경북김천 하이패스 vs GS칼텍스서울Kixx | away 51% / home 49% | 12-04 01:42 | scheduled |  |  |
| 2026-12-06 05:00 | 배구 | 천안 현대캐피탈 스카이워커스 vs 인천 대한항공 점보스 배구단 | away 35% / home 65% | 12-04 01:42 | scheduled |  |  |
| 2026-12-06 03:00 | 농구 | Portland Trail Blazers vs Memphis Grizzlies | away 28% / home 72% | 12-04 02:40 | scheduled |  |  |
| 2026-12-06 00:30 | 농구 | Detroit Pistons vs Boston Celtics | away 47% / home 53% | 12-04 02:40 | scheduled |  |  |
| 2026-12-05 07:00 | 배구 | KGC인삼공사프로배구단 vs 현대건설 힐스테이트 | away 53% / home 47% | 12-04 01:42 | scheduled |  |  |
| 2026-12-05 05:00 | 배구 | 서울 우리카드 한새 배구단 vs 안산 OK저축은행 러시앤캐시 배구단 | away 35% / home 65% | 12-04 01:42 | scheduled |  |  |
| 2026-12-05 02:30 | 농구 | Dallas Mavericks vs San Antonio Spurs | away 68% / home 32% | 12-04 02:40 | scheduled |  |  |
| 2026-12-05 00:00 | 농구 | Atlanta Hawks vs Philadelphia 76ers | away 43% / home 57% | 12-04 02:40 | scheduled |  |  |
| 2026-12-04 10:00 | 배구 | SOOP SOOPers vs 흥국생명핑크스파이더스 | away 78% / home 22% | 12-04 01:42 | scheduled |  |  |
| 2026-12-04 10:00 | 배구 | 대전 삼성화재 블루팡스 배구단 vs 구미 KB손해보험스타즈 | away 34% / home 66% | 12-04 01:42 | scheduled |  |  |
| 2026-12-04 03:00 | 농구 | Portland Trail Blazers vs Utah Jazz | away 17% / home 83% | 12-04 02:40 | scheduled |  |  |
