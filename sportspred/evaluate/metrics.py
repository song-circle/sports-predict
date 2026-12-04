"""확률 예측 지표. probs: (n, k) 각 행 합 1, y: (n,) 정답 열 번호. 결과 순서는 sport.outcomes 순서(축구 home, draw, away)."""
from __future__ import annotations

import numpy as np

EPS = 1e-15


def _onehot(y: np.ndarray, k: int) -> np.ndarray:
    out = np.zeros((len(y), k))
    out[np.arange(len(y)), y] = 1.0
    return out


def accuracy(p: np.ndarray, y: np.ndarray) -> float:
    return float(np.mean(p.argmax(axis=1) == y))


def brier(p: np.ndarray, y: np.ndarray) -> float:
    """다중 분류 Brier: 결과마다 (확률 - 정답)^2의 합을 경기 평균. 0이 완벽, 축구 무지성 1/3씩이면 0.667."""
    return float(np.mean(np.sum((p - _onehot(y, p.shape[1])) ** 2, axis=1)))


def log_loss(p: np.ndarray, y: np.ndarray) -> float:
    return float(-np.mean(np.log(np.clip(p[np.arange(len(y)), y], EPS, 1.0))))


def rps(p: np.ndarray, y: np.ndarray) -> float:
    """Ranked Probability Score: 순서 있는 결과(홈승 < 무 < 원정승)에 쓰는 축구 표준 지표. 누적 확률 차이 제곱 평균."""
    k = p.shape[1]
    cp, co = np.cumsum(p, axis=1), np.cumsum(_onehot(y, k), axis=1)
    return float(np.mean(np.sum((cp - co)[:, :-1] ** 2, axis=1) / (k - 1)))


def calibration_table(p: np.ndarray, y: np.ndarray, labels: list[str], bins: int = 10) -> dict[str, list[dict]]:
    """결과별로 예측 확률을 구간으로 나눠 '예측 평균 vs 실제 비율'. 잘 맞춘 모델은 두 값이 같다."""
    out: dict[str, list[dict]] = {}
    edges = np.linspace(0, 1, bins + 1)
    for j, name in enumerate(labels):
        pj, yj = p[:, j], (y == j).astype(float)
        rows = []
        for lo, hi in zip(edges[:-1], edges[1:]):
            m = (pj >= lo) & (pj < hi if hi < 1 else pj <= hi)
            if m.sum() == 0:
                continue
            rows.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": int(m.sum()), "predicted": float(pj[m].mean()), "observed": float(yj[m].mean())})
        out[name] = rows
    return out


def ece(p: np.ndarray, y: np.ndarray, bins: int = 10) -> float:
    """Expected Calibration Error(모든 결과 클래스를 합친 버전): 구간별 |예측 평균 - 실제 비율|을 표본 수로 가중 평균."""
    k = p.shape[1]
    pf, yf = p.ravel(), _onehot(y, k).ravel()
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(pf, edges[1:-1]), 0, bins - 1)
    total = 0.0
    for b in range(bins):
        m = idx == b
        if m.any():
            total += m.sum() * abs(pf[m].mean() - yf[m].mean())
    return float(total / len(pf))


def summary(p: np.ndarray, y: np.ndarray, ordered: bool = False) -> dict[str, float]:
    out = {"n": int(len(y)), "accuracy": accuracy(p, y), "brier": brier(p, y), "log_loss": log_loss(p, y), "ece": ece(p, y)}
    if ordered:
        out["rps"] = rps(p, y)
    return out
