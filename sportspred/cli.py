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
    else:
        raise SystemExit(f"unknown sport {sport}")


def cmd_check(args) -> None:
    with db.session() as conn:
        print(json.dumps(quality.run_all(conn)))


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
    c.set_defaults(fn=cmd_collect)

    sub.add_parser("check", help="run data integrity checks").set_defaults(fn=cmd_check)

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main(sys.argv[1:])
