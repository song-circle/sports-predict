"""모델 종류. 모두 fit(X, y) / predict_proba(X)만 맞추면 백테스트·실전 예측에 그대로 쓸 수 있다."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


@dataclass
class ModelSpec:
    sport: str
    name: str
    version: int
    algorithm: str          # 사람이 읽는 설명 (DB model.algorithm)
    kind: str               # base_rate | direct | logit | gbm
    features: list[str] = field(default_factory=list)
    params: dict[str, Any] = field(default_factory=dict)
    notes: str = ""
    primary: bool = False   # 실전 예측에 쓰는 종목 대표 모델

    def build(self, n_classes: int) -> "Fitted":
        if self.kind == "base_rate":
            return BaseRate(n_classes)
        if self.kind == "direct":
            return Direct(self.features)
        if self.kind == "logit":
            return Sklearn(self.features, make_pipeline(StandardScaler(), LogisticRegression(C=self.params.get("C", 1.0), max_iter=2000)), n_classes)
        if self.kind == "gbm":
            p = {"max_iter": 200, "learning_rate": 0.05, "max_depth": 3, "min_samples_leaf": 80, "l2_regularization": 1.0, **self.params}
            return Sklearn(self.features, HistGradientBoostingClassifier(random_state=0, **p), n_classes)
        raise ValueError(self.kind)


class Fitted:
    def fit(self, X: pd.DataFrame, y: np.ndarray) -> "Fitted":
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        raise NotImplementedError


class BaseRate(Fitted):
    """학습 기간의 결과 비율을 모든 경기에 똑같이(예: 축구 홈승 45%) — 가장 단순한 기준선."""

    def __init__(self, k: int):
        self.k = k
        self.p = np.full(k, 1.0 / k)

    def fit(self, X, y):
        self.p = np.bincount(y, minlength=self.k) / len(y)
        return self

    def predict_proba(self, X):
        return np.tile(self.p, (len(X), 1))


class Direct(Fitted):
    """이미 확률인 열을 그대로(예: 포아송 모델 확률). 학습 없음."""

    def __init__(self, cols: list[str]):
        self.cols = cols

    def predict_proba(self, X):
        p = X[self.cols].to_numpy(dtype=float)
        return p / p.sum(axis=1, keepdims=True)


class Sklearn(Fitted):
    def __init__(self, features: list[str], est, k: int):
        self.features, self.est, self.k = features, est, k

    def fit(self, X, y):
        self.est.fit(X[self.features].to_numpy(dtype=float), y)
        return self

    def predict_proba(self, X):
        raw = self.est.predict_proba(X[self.features].to_numpy(dtype=float))
        out = np.zeros((len(X), self.k))
        out[:, self.est.classes_] = raw          # 학습 때 없던 결과 열은 0
        out = np.clip(out, 1e-6, 1)
        return out / out.sum(axis=1, keepdims=True)

    def coefficients(self) -> dict | None:
        est = self.est.steps[-1][1] if hasattr(self.est, "steps") else self.est
        if not hasattr(est, "coef_"):
            return None
        return {str(c): dict(zip(self.features, map(float, row))) for c, row in zip(est.classes_, est.coef_)}
