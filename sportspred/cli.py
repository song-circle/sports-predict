"""명령줄: python -m sportspred <명령>.  (출력은 영어 — Windows 콘솔 코드 페이지 문제)"""
from __future__ import annotations

import argparse
import json
import sys

from sportspred import db, quality


def cmd_migrate(args) -> None:
    with db.session() as conn:
        applied = db.migrate(conn)
    print("applied:", ", ".join(applied) if applied else "nothing (up to date)")


def _collect(provider: str, provider_name: str, licence: str, job: str, records_fn) -> dict:
    from sportspred.ingest.base import IngestRun, ensure_provider

    with db.session() as conn:
        ensure_provider(conn, provider, provider_name, licence)
        conn.commit()
        with IngestRun(conn, provider, job) as run:
            run.save_all(records_fn())
        return {"run": run.id, **run.counts}


def cmd_collect(args) -> None:
    sport = args.sport
    if sport == "football":
        from sportspred.ingest import football_uk as fu

        src = fu.FootballUK()
        if args.fixtures:
            res = _collect(fu.PROVIDER, fu.PROVIDER_NAME, fu.LICENCE, "fixtures", lambda: src.fixtures(args.leagues.split(",")))
            print(json.dumps(res))
            return
        for league in args.leagues.split(","):
            for y in range(args.start, args.end + 1):
                code = fu.season_code(y)
                res = _collect(fu.PROVIDER, fu.PROVIDER_NAME, fu.LICENCE, f"season {league} {code}", lambda: src.season(league, code))
                print(league, code, json.dumps(res))
    elif sport == "baseball":
        from datetime import date, timedelta

        from sportspred.ingest import mlb

        src = mlb.MLB()
        with db.session() as conn:
            skip = _done_with_players(conn, mlb.PROVIDER)
        if args.recent:
            t = date.today()
            ranges = [((t - timedelta(days=3)).isoformat(), (t + timedelta(days=7)).isoformat())]
        else:
            ranges = [(f"{y}-03-01", f"{y}-11-30") for y in range(args.start, args.end + 1)]
        for a, b in ranges:
            res = _collect(mlb.PROVIDER, mlb.PROVIDER_NAME, mlb.LICENCE, f"schedule {a}..{b}", lambda: src.records(a, b, skip))
            print(a, b, json.dumps(res))
    elif sport == "basketball":
        from datetime import date, timedelta

        from sportspred.ingest import nba_espn as nba

        src = nba.NBA()
        with db.session() as conn:
            skip = _done_with_players(conn, nba.PROVIDER)
        if args.recent:
            t = date.today()
            ranges = [(t - timedelta(days=3), t + timedelta(days=7))]
        else:
            ranges = [nba.season_range(y + 1) for y in range(args.start, args.end + 1)]
        for a, b in ranges:
            res = _collect(nba.PROVIDER, nba.PROVIDER_NAME, nba.LICENCE, f"scoreboard {a}..{b}",
                           lambda: src.records(a, b, skip, summaries_for_scheduled=args.recent))
            print(a, b, json.dumps(res))
    elif sport == "volleyball":
        from datetime import date, timedelta

        from sportspred.ingest import kovo

        src = kovo.KOVO()
        with db.session() as conn:
            skip = _done_with_players(conn, kovo.PROVIDER)
        if args.recent:
            t = date.today()
            y = t.year if t.month >= 7 else t.year - 1
            res = _collect(kovo.PROVIDER, kovo.PROVIDER_NAME, kovo.LICENCE, f"recent {kovo.season_label(y)}",
                           lambda: src.records(y, skip, since=t - timedelta(days=3), until=t + timedelta(days=7)))
            print(json.dumps(res))
            return
        for y in range(args.start, args.end + 1):
            res = _collect(kovo.PROVIDER, kovo.PROVIDER_NAME, kovo.LICENCE, f"season {kovo.season_label(y)}", lambda: src.records(y, skip))
            print(kovo.season_label(y), json.dumps(res))
    else:
        raise SystemExit(f"unknown sport {sport}")


def _done_with_players(conn, provider: str) -> set[str]:
    """박스스코어(선수 기록)까지 저장한 끝난 경기 — 다시 받지 않는다."""
    return {r["external_id"] for r in conn.execute(
        """SELECT DISTINCT s.external_id FROM match_source s JOIN match m ON m.id = s.match_id
           JOIN player_match pm ON pm.match_id = m.id WHERE s.provider = %s AND m.status = 'finished'""", (provider,))}


def cmd_backtest(args) -> None:
    from sportspred.evaluate import backtest
    from sportspred.features.common import load_matches, market_probs
    from sportspred.models import registry

    fm = registry.feature_module(args.sport)
    leagues = args.leagues.split(",") if args.leagues else None
    with db.session() as conn:
        frame = fm.build(load_matches(conn, args.sport, leagues), conn)
        market = market_probs(conn, args.sport) or None
        seasons = sorted(frame.loc[frame["status"] == "finished", "season"].unique())
        test_seasons = seasons[-args.test_seasons:]
        for spec in registry.models(args.sport):
            if args.model and spec.name != args.model:
                continue
            res = backtest.run(frame, spec, test_seasons, burn_in=args.burn_in, market=market)
            run_id = backtest.save(conn, res, scope=",".join(leagues) if leagues else "all") if not args.dry else None
            m = res.metrics
            print(f"{spec.name:12s} v{spec.version} run={run_id} n={m['n']} acc={m['accuracy']:.4f} brier={m['brier']:.4f} "
                  f"logloss={m['log_loss']:.4f} ece={m['ece']:.4f}" + (f" rps={m['rps']:.4f}" if 'rps' in m else ""))
            if res.baselines:
                print("   ", json.dumps({k: {kk: round(vv, 4) for kk, vv in v.items()} for k, v in res.baselines.items()}))


def cmd_check(args) -> None:
    with db.session() as conn:
        print(json.dumps(quality.run_all(conn)))


def cmd_predict(args) -> None:
    from sportspred import predict

    with db.session() as conn:
        for sport in args.sports.split(","):
            print(json.dumps(predict.predict(conn, sport, days=args.days)))


def cmd_settle(args) -> None:
    from sportspred import predict

    with db.session() as conn:
        print(json.dumps({"settled": predict.settle(conn)}))


def cmd_report(args) -> None:
    from sportspred import report

    with db.session() as conn:
        print(json.dumps(report.generate(conn, args.langs.split(","), report.default_client(), limit=args.limit)))


def cmd_seed_demo(args) -> None:
    from sportspred import demo

    with db.session() as conn:
        print(json.dumps(demo.seed(conn, members=args.members)))


def cmd_admin(args) -> None:
    import uvicorn

    uvicorn.run("sportspred.admin.app:app", host=args.host, port=args.port)


def cmd_export_docs(args) -> None:
    from sportspred import docs_export

    with db.session() as conn:
        print(chr(10).join(docs_export.export(conn)))


def cmd_monitor(args) -> None:
    from sportspred import monitor

    with db.session() as conn:
        print(json.dumps(monitor.run_all(conn)))


def cmd_daily(args) -> None:
    """스케줄러가 하루 몇 번 부르는 한 바퀴: 최근 결과·예정 경기 수집 → 정합성 검사 → 채점 → 예측 → 감시.
    한 단계가 실패해도 다음 단계는 돈다(실패는 ingest_run·alert에 남는다)."""
    from datetime import date

    t = date.today()
    fy = t.year if t.month >= 7 else t.year - 1
    steps = [
        ("collect football season", ["collect", "football", "--start", str(fy), "--end", str(fy)]),
        ("collect football fixtures", ["collect", "football", "--fixtures"]),
        ("collect baseball", ["collect", "baseball", "--recent"]),
        ("collect basketball", ["collect", "basketball", "--recent"]),
        ("collect volleyball", ["collect", "volleyball", "--recent"]),
        ("check", ["check"]),
        ("settle", ["settle"]),
        ("predict", ["predict"]),
        ("report", ["report"]),
        ("monitor", ["monitor"]),
    ]
    for name, argv in steps:
        print(f"== {name}", flush=True)
        try:
            main(argv)
        except Exception as e:          # noqa: BLE001 — 다음 단계는 계속
            print(f"!! {name} failed: {type(e).__name__}: {e}", flush=True)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="sportspred")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("migrate", help="apply DB migrations").set_defaults(fn=cmd_migrate)

    c = sub.add_parser("collect", help="collect matches from a provider")
    c.add_argument("sport", choices=["football", "basketball", "baseball", "volleyball"])
    c.add_argument("--leagues", default="E0,SP1,D1,I1,F1")
    c.add_argument("--start", type=int, default=2015, help="first season start year")
    c.add_argument("--end", type=int, default=2025, help="last season start year")
    c.add_argument("--fixtures", action="store_true", help="upcoming fixtures instead of seasons")
    c.add_argument("--recent", action="store_true", help="last 3 days + next 7 days (scheduler)")
    c.set_defaults(fn=cmd_collect)

    b = sub.add_parser("backtest", help="walk-forward backtest of every model of a sport")
    b.add_argument("sport", choices=["football", "basketball", "baseball", "volleyball"])
    b.add_argument("--leagues", default=None)
    b.add_argument("--model", default=None)
    b.add_argument("--test-seasons", type=int, default=8)
    b.add_argument("--burn-in", type=int, default=1)
    b.add_argument("--dry", action="store_true", help="do not save to DB")
    b.set_defaults(fn=cmd_backtest)

    sub.add_parser("check", help="run data integrity checks").set_defaults(fn=cmd_check)

    pr = sub.add_parser("predict", help="store pre-match predictions of the primary model (immutable)")
    pr.add_argument("--sports", default="football,basketball,baseball,volleyball")
    pr.add_argument("--days", type=int, default=7)
    pr.set_defaults(fn=cmd_predict)
    sub.add_parser("settle", help="score predictions of finished matches").set_defaults(fn=cmd_settle)
    rp = sub.add_parser("report", help="write AI match reports for upcoming predictions (numbers only from the model)")
    rp.add_argument("--langs", default="ko,en,ja")
    rp.add_argument("--limit", type=int, default=50)
    rp.set_defaults(fn=cmd_report)
    sub.add_parser("monitor", help="raise alerts for failed collection, missing data, drift").set_defaults(fn=cmd_monitor)
    sd = sub.add_parser("seed-demo", help="fake members/subscriptions/payments for the admin demo (@example.com)")
    sd.add_argument("--members", type=int, default=150)
    sd.set_defaults(fn=cmd_seed_demo)
    ad = sub.add_parser("admin", help="run the admin web app")
    ad.add_argument("--host", default="127.0.0.1")
    ad.add_argument("--port", type=int, default=8000)
    ad.set_defaults(fn=cmd_admin)
    sub.add_parser("export-docs", help="write backtest report and prediction log markdown from the DB").set_defaults(fn=cmd_export_docs)
    sub.add_parser("daily", help="collect recent -> check -> settle -> predict -> monitor").set_defaults(fn=cmd_daily)

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main(sys.argv[1:])
