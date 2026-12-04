import os

import pytest

from sportspred import db

TEST_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://sports:sports-local-dev@127.0.0.1:5432/sports_test")


@pytest.fixture()
def conn():
    """테스트마다 빈 스키마에 마이그레이션을 적용한 연결."""
    c = db.connect(TEST_URL)
    db.reset(c)
    db.migrate(c)
    yield c
    c.rollback()
    c.close()
