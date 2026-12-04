"""명령줄: 모든 하위 명령이 불러와지고 도움말이 나온다(문법 오류·빠진 연결 방지)."""
import pytest

from sportspred import cli

COMMANDS = ["migrate", "collect", "backtest", "check", "predict", "settle", "report", "monitor",
            "seed-demo", "admin", "export-docs", "daily"]


@pytest.mark.parametrize("name", COMMANDS)
def test_subcommand_help(name, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main([name, "--help"])
    assert e.value.code == 0
    assert "usage" in capsys.readouterr().out
