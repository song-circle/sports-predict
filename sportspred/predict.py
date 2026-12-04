"""실전 예측 장부: 경기 전에 예측을 남기고(고칠 수 없음), 경기가 끝나면 자동으로 채점한다.

predict: 종목 대표 모델을 지금까지 끝난 경기 전체로 학습 → 앞으로 N일 안의 예정 경기 확률을 prediction에 넣는다.
         이미 같은 모델로 예측한 경기는 건너뛴다(처음 낸 예측이 그대로 기록에 남는다).
settle : 예측이 있는 경기가 끝나면 결과·정답 여부·Brier·Log Loss를 prediction_result에 넣는다.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from sportspred.evaluate.backtest import ensure_model, labels
from sportspred.features.common import load_matches
from sportspred.models import registry

# 리포트·화면에 같이 남길 경기 정보(변수 외)
CONTEXT_COLS = ["league", "season", "home", "away", "kickoff_at"]


def _jsonable(v):
    if isinstance(v, (np.floating, float)):
        return None if math.isnan(float(v)) else round(float(v), 5)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.isoformat()
    return v


def predict(conn, sport: str, days: int = 7, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    spec = registry.primary(sport)
    fm = registry.feature_module(sport)
    frame = fm.build(load_matches(conn, sport), conn)
    outcomes = registry.SPORT_OUTCOMES[sport]
    done = frame[(frame["status"] == "finished") & (frame["kickoff_at"] < now)]
    seasons = sorted(done["season"].unique())
    train = done[done["season"] != seasons[0]] if len(seasons) > 1 else done
    upcoming = frame[(frame["status"] == "scheduled") & (frame["kickoff_at"] > now) &
                     (frame["kickoff_at"] <= now + timedelta(days=days))]
    if upcoming.empty or len(train) < 200:
        return {"sport": sport, "model": f"{spec.name}@v{spec.version}", "upcoming": len(upcoming), "inserted": 0, "train_n": len(train)}
    model = spec.build(len(outcomes)).fit(train, labels(train, outcomes))
    P = model.predict_proba(upcoming)
    model_id = ensure_model(conn, spec)
    as_of = done["kickoff_at"].max().to_pydatetime()
    existing = {r["match_id"] for r in conn.execute("SELECT match_id FROM prediction WHERE model_id = %s", (model_id,))}
    inserted = 0
    for i, r in enumerate(upcoming.itertuples(index=False)):
        if int(r.match_id) in existing:
            continue
        # 모델 입력 변수 + 종목 전체 변수(리포트가 설명에 쓰는 값)
        feats = {c: _jsonable(getattr(r, c)) for c in dict.fromkeys(list(spec.features) + list(fm.FEATURES))}
        feats["_context"] = {c: _jsonable(getattr(r, c)) for c in CONTEXT_COLS}
        feats["_train_n"] = len(train)
        conn.execute(
            "INSERT INTO prediction (model_id, match_id, probs, features, features_as_of) VALUES (%s, %s, %s, %s, %s)",
            (model_id, int(r.match_id), json.dumps({o: round(float(P[i, j]), 5) for j, o in enumerate(outcomes)}),
             json.dumps(feats, ensure_ascii=False), as_of),
        )
        inserted += 1
    conn.commit()
    return {"sport": sport, "model": f"{spec.name}@v{spec.version}", "upcoming": len(upcoming), "inserted": inserted, "train_n": len(train)}


def settle(conn) -> int:
    rows = conn.execute(
        """SELECT p.id, p.probs, m.result FROM prediction p JOIN match m ON m.id = p.match_id
           LEFT JOIN prediction_result r ON r.prediction_id = p.id
           WHERE r.prediction_id IS NULL AND m.status = 'finished' AND m.result IS NOT NULL""").fetchall()
    for r in rows:
        probs, outcome = r["probs"], r["result"]
        pick = max(probs, key=probs.get)
        brier = sum((probs.get(o, 0.0) - (1.0 if o == outcome else 0.0)) ** 2 for o in probs)
        ll = -math.log(max(probs.get(outcome, 0.0), 1e-15))
        conn.execute(
            "INSERT INTO prediction_result (prediction_id, outcome, correct, brier, log_loss) VALUES (%s, %s, %s, %s, %s)",
            (r["id"], outcome, pick == outcome, brier, ll),
        )
    conn.commit()
    return len(rows)
