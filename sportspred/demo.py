"""관리자 화면 시연용 가짜 회원·구독·결제·이용 데이터. 이메일은 모두 @example.com, 결제 번호는 demo- 로 시작한다.

실제 결제 연동은 하지 않는다. 운영에서는 결제대행사(PG) 웹훅이 payment 표를 채운다(docs/operations.md).
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

PLANS = [
    ("basic", "베이직(축구)", 9900, ["football"], 30),
    ("pro", "프로(4종목)", 19900, ["football", "basketball", "baseball", "volleyball"], 200),
    ("premium", "프리미엄(4종목·리포트 무제한)", 39000, ["football", "basketball", "baseball", "volleyball"], None),
]
FAMILY = ["김", "이", "박", "최", "정", "강", "조", "윤", "장", "임", "한", "오", "서", "신", "권"]
GIVEN = ["민준", "서연", "도윤", "지우", "하준", "서윤", "시우", "하은", "주원", "지민", "예준", "수아", "건우", "채원", "현우"]
LOCALES = ["ko"] * 7 + ["en"] * 2 + ["ja"]


def seed(conn, members: int = 150, days: int = 180, rng_seed: int = 7) -> dict:
    rng = random.Random(rng_seed)
    now = datetime.now(timezone.utc)
    for code, name, price, sports, quota in PLANS:
        conn.execute(
            """INSERT INTO plan (code, name, price_krw, sports, report_quota) VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name, price_krw = EXCLUDED.price_krw""",
            (code, name, price, sports, quota))
    if conn.execute("SELECT count(*) AS n FROM member WHERE email LIKE '%%@example.com'").fetchone()["n"]:
        return {"members": 0, "note": "demo data already present"}
    refs = [r["id"] for r in conn.execute("SELECT id FROM prediction ORDER BY id DESC LIMIT 500")]
    counts = {"members": 0, "subscriptions": 0, "payments": 0, "usage": 0}
    for i in range(members):
        joined = now - timedelta(days=rng.uniform(0, days))
        status = rng.choices(["active", "suspended", "withdrawn"], [0.9, 0.03, 0.07])[0]
        mid = conn.execute(
            "INSERT INTO member (email, name, locale, status, created_at) VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (f"demo{i + 1:03d}@example.com", rng.choice(FAMILY) + rng.choice(GIVEN), rng.choice(LOCALES), status, joined),
        ).fetchone()["id"]
        counts["members"] += 1
        if rng.random() < 0.35:          # 무료 회원
            continue
        plan = rng.choices(PLANS, [0.45, 0.4, 0.15])[0]
        start = joined + timedelta(days=rng.uniform(0, 3))
        churn_at = start + timedelta(days=rng.uniform(20, 200)) if rng.random() < 0.3 else None
        t, sub_id = start, None
        while t < now:
            end = t + timedelta(days=30)
            ok = rng.random() > 0.04
            if sub_id is None:
                sub_id = conn.execute(
                    """INSERT INTO subscription (member_id, plan_code, status, started_at, ends_at)
                       VALUES (%s, %s, 'active', %s, %s) RETURNING id""", (mid, plan[0], start, end)).fetchone()["id"]
                counts["subscriptions"] += 1
            pay_status = "paid" if ok else "failed"
            if ok and rng.random() < 0.02:
                pay_status = "refunded"
            conn.execute(
                """INSERT INTO payment (member_id, subscription_id, amount, status, pg, pg_tx_id, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (mid, sub_id, plan[2], pay_status, rng.choice(["toss", "kakaopay", "nicepay"]), f"demo-{mid}-{int(t.timestamp())}", t))
            counts["payments"] += 1
            if not ok or (churn_at and end > churn_at) or status != "active":
                final = "past_due" if not ok else "cancelled"
                conn.execute("UPDATE subscription SET status = %s, ends_at = %s, cancelled_at = %s WHERE id = %s",
                             (final, end, end if final == "cancelled" else None, sub_id))
                break
            conn.execute("UPDATE subscription SET ends_at = %s WHERE id = %s", (end, sub_id))
            t = end
        # 이용 기록(최근 30일)
        for _ in range(rng.randint(0, 60)):
            at = now - timedelta(days=rng.uniform(0, 30))
            kind = rng.choices(["view_prediction", "view_report", "login", "api_call"], [0.5, 0.25, 0.2, 0.05])[0]
            conn.execute("INSERT INTO usage_event (member_id, kind, ref_id, created_at) VALUES (%s, %s, %s, %s)",
                         (mid, kind, rng.choice(refs) if refs and kind.startswith("view") else None, at))
            counts["usage"] += 1
    conn.execute("UPDATE subscription SET status = 'expired' WHERE status = 'active' AND ends_at < now()")
    conn.commit()
    return counts
