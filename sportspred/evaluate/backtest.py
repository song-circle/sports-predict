"""시간순 백테스트(walk-forward): 시즌 S를 맞힐 때는 S가 시작하기 전에 끝난 경기로만 학습한다.

- 학습/검증 분리: 시즌 경계로 자르고, 섞지 않는다(무작위 분할은 미래 경기가 학습에 들어가므로 쓰지 않음).
- 첫 시즌(burn-in)은 변수가 아직 쌓이지 않아 학습에서 뺀다.
- 같은 검증 경기에 대해 기준선(학습 기간 결과 비율, 배당 시장 확률)도 함께 채점해 비교한다.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass

import numpy as np
import pandas as pd

from sportspred.evaluate import metrics
from sportspred.models.base import ModelSpec
from sportspred.models.registry import SPORT_OUTCOMES


@dataclass
class BacktestResult:
    spec: ModelSpec
    test: pd.DataFrame          # match_id, season, kickoff_at, y, p_<outcome>...
    metrics: dict
    by_season: dict
    calibration: dict
    baselines: dict


def git_commit() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return None


def labels(frame: pd.DataFrame, outcomes: list[str]) -> np.ndarray:
    return frame["result"].map({o: i for i, o in enumerate(outcomes)}).to_numpy()


def run(frame: pd.DataFrame, spec: ModelSpec, test_seasons: list[str], burn_in: int = 1,
        market: dict[int, dict[str, float]] | None = None) -> BacktestResult:
    outcomes = SPORT_OUTCOMES[spec.sport]
    done = frame[frame["status"] == "finished"].copy()
    seasons = sorted(done["season"].unique())
    excluded = set(seasons[:burn_in])
    parts = []
    for s in test_seasons:
        test = done[done["season"] == s]
        if test.empty:
            continue
        start = test["kickoff_at"].min()
        train = done[(done["kickoff_at"] < start) & (~done["season"].isin(excluded))]
        if len(train) < 200:
            continue
        model = spec.build(len(outcomes)).fit(train, labels(train, outcomes))
        p = model.predict_proba(test)
        part = test[["match_id", "season", "league", "kickoff_at"]].copy()
        part["y"] = labels(test, outcomes)
        for i, o in enumerate(outcomes):
            part[f"p_{o}"] = p[:, i]
        part["train_n"] = len(train)
        parts.append(part)
    test = pd.concat(parts, ignore_index=True)
    P = test[[f"p_{o}" for o in outcomes]].to_numpy()
    y = test["y"].to_numpy()
    ordered = spec.sport == "football"
    by_season = {}
    for s, g in test.groupby("season"):
        by_season[s] = metrics.summary(g[[f"p_{o}" for o in outcomes]].to_numpy(), g["y"].to_numpy(), ordered) | {"train_n": int(g["train_n"].iloc[0])}

    baselines = {}
    if market:
        have = test["match_id"].isin(market.keys())
        sub = test[have]
        if len(sub):
            Pm = np.array([[market[m].get(o, 0.0) for o in outcomes] for m in sub["match_id"]])
            Pm = Pm / Pm.sum(axis=1, keepdims=True)
            Pmodel = sub[[f"p_{o}" for o in outcomes]].to_numpy()
            baselines["market_pre_odds"] = metrics.summary(Pm, sub["y"].to_numpy(), ordered)
            baselines["model_on_same_matches"] = metrics.summary(Pmodel, sub["y"].to_numpy(), ordered)
    return BacktestResult(spec, test, metrics.summary(P, y, ordered), by_season,
                          metrics.calibration_table(P, y, outcomes), baselines)


def save(conn, res: BacktestResult, scope: str) -> int:
    spec = res.spec
    model_id = ensure_model(conn, spec)
    t = res.test
    run_id = conn.execute(
        """INSERT INTO backtest_run (model_id, scope, test_from, test_to, n_matches, metrics, calibration, by_season, baselines, git_commit)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (model_id, scope, t["kickoff_at"].min().date(), t["kickoff_at"].max().date(), len(t), json.dumps(res.metrics),
         json.dumps(res.calibration), json.dumps(res.by_season), json.dumps(res.baselines), git_commit()),
    ).fetchone()["id"]
    outcomes = SPORT_OUTCOMES[spec.sport]
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO backtest_prediction (run_id, match_id, probs, outcome) VALUES (%s, %s, %s, %s)",
            [(run_id, int(r.match_id), json.dumps({o: round(float(getattr(r, f"p_{o}")), 5) for o in outcomes}), outcomes[int(r.y)])
             for r in t.itertuples(index=False)],
        )
    conn.commit()
    return run_id


def ensure_model(conn, spec: ModelSpec) -> int:
    row = conn.execute("SELECT id FROM model WHERE sport = %s AND name = %s AND version = %s", (spec.sport, spec.name, spec.version)).fetchone()
    if row:
        return row["id"]
    return conn.execute(
        """INSERT INTO model (sport, name, version, algorithm, features, params, notes, git_commit)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (spec.sport, spec.name, spec.version, spec.algorithm, spec.features, json.dumps(spec.params), spec.notes, git_commit()),
    ).fetchone()["id"]
