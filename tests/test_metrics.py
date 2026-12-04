import numpy as np
import pytest

from sportspred.evaluate import metrics as M


def test_perfect_and_uniform():
    y = np.array([0, 1, 2])
    perfect = np.eye(3)
    assert M.accuracy(perfect, y) == 1 and M.brier(perfect, y) == 0 and M.log_loss(perfect, y) == pytest.approx(0, abs=1e-9)
    uni = np.full((3, 3), 1 / 3)
    assert M.brier(uni, y) == pytest.approx(2 / 3)
    assert M.log_loss(uni, y) == pytest.approx(np.log(3))


def test_rps_rewards_near_miss():
    y = np.array([0])                      # 홈승
    near = np.array([[0.2, 0.8, 0.0]])     # 무에 걸었으나 홈 쪽
    far = np.array([[0.2, 0.0, 0.8]])      # 원정에 걸음
    assert M.rps(near, y) < M.rps(far, y)
    assert M.brier(near, y) == pytest.approx(M.brier(far, y))   # Brier는 둘을 구분 못 함


def test_calibration_of_calibrated_model():
    rng = np.random.default_rng(0)
    p1 = rng.uniform(0.05, 0.95, 20000)
    y = (rng.uniform(size=p1.size) < p1).astype(int)
    P = np.c_[1 - p1, p1]
    y_idx = y                               # 열 1 = 사건 발생
    assert M.ece(P, y_idx) < 0.02
    rows = M.calibration_table(P, y_idx, ["no", "yes"])["yes"]
    assert all(abs(r["predicted"] - r["observed"]) < 0.05 for r in rows if r["n"] > 500)
