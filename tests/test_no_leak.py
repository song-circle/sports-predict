"""변수 계산이 미래 경기 결과를 보지 않는지: 뒤 경기 결과를 바꿔도 앞 경기 변수는 그대로여야 한다."""
from datetime import datetime, timedelta, timezone

import pandas as pd

from sportspred.features import football


def frame(last_score):
    t0 = datetime(2024, 8, 10, 15, tzinfo=timezone.utc)
    rows = []
    teams = [1, 2, 3, 4]
    k = 0
    for week in range(6):
        for h, a in [(teams[week % 4], teams[(week + 1) % 4]), (teams[(week + 2) % 4], teams[(week + 3) % 4])]:
            k += 1
            rows.append(dict(match_id=k, league="E0", season="2024-25", kickoff_at=pd.Timestamp(t0 + timedelta(days=7 * week)),
                             status="finished", home_id=h, away_id=a, home="", away="", home_score=1, away_score=0,
                             result="home", home_stats={"shots": 10, "shots_on_target": 4}, away_stats={"shots": 8, "shots_on_target": 2}))
    rows[-1].update(home_score=last_score, away_score=0)
    return pd.DataFrame(rows)


def test_future_result_does_not_change_past_features():
    a = football.build(frame(1)).set_index("match_id")[football.FEATURES]
    b = football.build(frame(7)).set_index("match_id")[football.FEATURES]
    last = a.index.max()
    pd.testing.assert_frame_equal(a.drop(index=last), b.drop(index=last))


def test_same_kickoff_matches_do_not_see_each_other():
    f = frame(1)
    out = football.build(f).set_index("match_id")
    # 1주차 두 경기는 동시에 시작 → 둘 다 경기 전 기록이 없어야 한다
    assert out.loc[1, "games_h"] == 0 and out.loc[2, "games_h"] == 0
