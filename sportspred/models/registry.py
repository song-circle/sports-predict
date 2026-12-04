"""종목별 모델 목록. 종목마다 독립된 변수·모델을 쓴다. 바꿀 때는 version을 올려 개선 이력을 남긴다."""
from __future__ import annotations

from sportspred.models.base import ModelSpec

SPORT_OUTCOMES = {
    "football": ["home", "draw", "away"],
    "basketball": ["home", "away"],
    "baseball": ["home", "away"],
    "volleyball": ["home", "away"],
}


def _feature_module(sport: str):
    if sport == "football":
        from sportspred.features import football as m
    elif sport == "basketball":
        from sportspred.features import basketball as m
    elif sport == "baseball":
        from sportspred.features import baseball as m
    elif sport == "volleyball":
        from sportspred.features import volleyball as m
    else:
        raise ValueError(sport)
    return m


def feature_module(sport: str):
    return _feature_module(sport)


def models(sport: str) -> list[ModelSpec]:
    F = _feature_module(sport).FEATURES
    specs: dict[str, list[ModelSpec]] = {
        "football": [
            ModelSpec("football", "base_rate", 1, "학습 기간 결과 비율(기준선)", "base_rate"),
            ModelSpec("football", "elo_logit", 1, "Elo 점수 차 → 다항 로지스틱 회귀", "logit", ["elo_diff"]),
            ModelSpec("football", "poisson", 1, "지수 가중 공격·수비 세기 → 포아송 득점 분포(학습 없음)", "direct",
                      ["pois_home", "pois_draw", "pois_away"]),
            ModelSpec("football", "logit_full", 1, "전체 변수 다항 로지스틱 회귀(표준화, L2)", "logit", F, {"C": 0.1}, primary=True),
            ModelSpec("football", "gbm", 1, "전체 변수 그래디언트 부스팅(얕은 트리)", "gbm", F),
        ],
    }
    if sport in specs:
        return specs[sport]
    return _feature_module(sport).MODELS


def primary(sport: str) -> ModelSpec:
    return next(m for m in models(sport) if m.primary)
