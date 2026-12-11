from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from hwbench.environment.environment_file import Location
from hwbench.hwbench import INTERRUPTED_STATUS, format_output, main, parse_options


def output(context: str | None, location: Location | None = None) -> dict:
    config = MagicMock()
    config.to_dict.return_value = {}
    return format_output({}, {}, {}, config, context, location)


def test_context():
    """The context of the run is kept in results.json, stripped."""
    assert output("  bios-v2 ")["context"] == "bios-v2"


@pytest.mark.parametrize("context", [None, "", "   "])
def test_without_context(context):
    """The context is optional: without it, results.json has no context."""
    assert "context" not in output(context)


def test_location():
    """The location of the server is kept in results.json, only when given."""
    assert output(None, Location(["PA3", "A12"]))["location"] == {"path": ["PA3", "A12"], "separator": "/"}
    assert "location" not in output(None)


def test_context_option():
    with patch("sys.argv", ["hwbench", "-j", "jobs.conf", "--context", "new thermal paste"]):
        assert parse_options().context == "new thermal paste"
    with patch("sys.argv", ["hwbench", "-j", "jobs.conf"]):
        assert parse_options().context is None


def test_environment_option():
    with patch("sys.argv", ["hwbench", "-j", "jobs.conf", "-e", "environment.cfg"]):
        assert parse_options().environment == "environment.cfg"
    with patch("sys.argv", ["hwbench", "-j", "jobs.conf"]):
        assert parse_options().environment is None


def test_topology_option():
    with patch("sys.argv", ["hwbench", "-j", "jobs.conf", "-t", "topology.json"]):
        assert parse_options().topology == "topology.json"
    with patch("sys.argv", ["hwbench", "-j", "jobs.conf"]):
        assert parse_options().topology is None


@pytest.mark.parametrize("option", ["-m", "--monitoring-config"])
def test_replaced_monitoring_config_option(option, capsys):
    """-m/--monitoring-config stops hwbench with the option replacing it."""
    with patch("sys.argv", ["hwbench", "-j", "jobs.conf", option, "monitoring.cfg"]), pytest.raises(SystemExit):
        parse_options()
    assert f"{option} is replaced by -e/--environment" in capsys.readouterr().err


def test_interrupted(capsys):
    """A Ctrl-C stops hwbench with a message, not a traceback, and the exit status of a SIGINT."""
    with patch("hwbench.hwbench.run_hwbench", side_effect=KeyboardInterrupt), pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == INTERRUPTED_STATUS
    assert capsys.readouterr().err == "\nhwbench: interrupted, results.json is not written\n"
