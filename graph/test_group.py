from types import SimpleNamespace

import numpy as np
import pytest

from graph.auto_group import liquid_cooled
from graph.common import datapoint
from graph.group import named_servers, round_step, statistics_labels


def test_statistics_labels():
    """The curves give their [min; mean; stddev; max], aligned on each other."""
    labels = statistics_labels({"SRV1": np.array([1.0, 3.0]), "SERVER2": np.array([10.0, 30.0])})
    assert labels == {
        "SRV1": "SRV1    [ 1.0;  2.0;  1.0;  3.0]",
        "SERVER2": "SERVER2 [10.0; 20.0; 10.0; 30.0]",
    }


def test_named_servers():
    """Every server is named when the legend holds them, else the highest and the lowest means fill it."""
    few = {f"SRV{index}": np.array([float(index)]) for index in range(4)}
    assert named_servers(few, 4) == (list(few), [])
    fleet = {f"SRV{index}": np.array([float(index), 1.0]) for index in range(10)}
    assert named_servers(fleet, 6) == (["SRV9", "SRV8", "SRV7"], ["SRV1", "SRV0"])
    assert named_servers(fleet, 1) == (["SRV9"], ["SRV0"])


def test_round_step():
    """The smallest round step keeping up to 15 ticks: precise for a rack, and for a site."""
    assert round_step(4336.0) == 500
    assert round_step(1306.2) == 100
    assert round_step(69376.0) == 5000
    assert round_step(150000.0) == 10000
    assert round_step(0) == 1.0


def test_human_format():
    """1000 is shown 1.00K, as the values above it."""
    from graph.graph import Graph

    graph = Graph.__new__(Graph)
    assert [graph.human_format(value) for value in (999.0, 1000.0, 1500.0, 1e6)] == [
        "999.00",
        "1.00K",
        "1.50K",
        "1.00M",
    ]


def test_zero_is_not_merged_with_the_frame(tmp_path):
    """The axes starting at 0 leave a margin before it, without any negative tick shown."""
    from types import SimpleNamespace

    from graph.graph import Graph

    args = SimpleNamespace(width=1920, height=1080, title="", format="png", engine="cairo", dpi=100, verbose=False)
    graph = Graph(args, "title", "x", "y", tmp_path, "zero")
    graph.get_ax().plot([0, 600], [0, 500])
    graph.prepare_axes(30, 5, (None, 50, 25))
    # 2% of 670 workers would be beyond the step of 4 of the minor ticks: the margin stays under it
    workers = Graph(args, "title", "x", "y", tmp_path, "workers")
    workers.get_ax().plot([32, 670], [1, 2])
    workers.prepare_axes(8, 4)
    assert -4 < workers.get_ax().get_xlim()[0] < 0
    for limits, ticks in (
        (graph.get_ax().get_xlim(), graph.get_ax().get_xticks()),
        (graph.get_ax().get_ylim(), graph.get_ax().get_yticks()),
    ):
        assert limits[0] < 0
        assert all(tick >= 0 for tick in ticks if limits[0] <= tick <= limits[1])


def test_statistics_ignore_the_gaps():
    """The gaps of a device that did not answer, NaN, are left out of the statistics of the legend."""
    from graph.graph import statistics_in_label

    assert statistics_in_label("CDU", np.array([20.0, np.nan, 22.0])) == "CDU [20.0; 21.0; 1.0; 22.0]"


def test_warm_up():
    """Only the first windows below the 5th percentile are the warm up: a later dip is not part of it."""
    from graph.graph import window_statistics_in_label
    from graph.windows import warm_up, without_warm_up

    serie = np.array([100.0, 300.0] + [1000.0] * 20 + [500.0] + [1000.0] * 5)
    assert list(np.flatnonzero(warm_up(serie))) == [0, 1]
    assert np.isnan(without_warm_up(serie)[:2]).all()
    assert without_warm_up(serie)[22] == 500.0
    # The first gaps are skipped, a gap after the first window ends the warm up
    assert list(np.flatnonzero(warm_up(np.concatenate(([np.nan], serie))))) == [1, 2]
    assert list(np.flatnonzero(warm_up(np.concatenate(([100.0, np.nan], serie[1:]))))) == [0]
    # Too few windows to tell: no warm up, the legend gives their lowest and highest
    assert not warm_up(np.array([1.0, 9.0])).any()
    assert window_statistics_in_label("CPU", np.array([1.0, 9.0])) == "CPU [1.0; 5.0; 4.0; 9.0]"
    # The percentiles of all the windows, the mean and stddev of the ones after the warm up
    drawn = serie[2:]
    assert window_statistics_in_label("BMC", serie) == (
        f"BMC [{np.percentile(serie, 5):.1f}; {drawn.mean():.1f}; {drawn.std():.1f}; {np.percentile(serie, 95):.1f}]"
    )


@pytest.mark.parametrize(
    ("option", "value", "warned"),
    [("", 0, True), ("zero", 0, False), ("last", 42.0, False)],
)
def test_missing_datapoint(capsys, option, value, warned):
    """A missing sample of a server is replaced as --ignore-missing-datapoint says: the group and chassis
    graphs counted 0 watts whatever the option."""
    args = SimpleNamespace(ignore_missing_datapoint=option)
    assert datapoint(args, [40.0, 42.0], 1, "srv01/job") == 42.0
    assert datapoint(args, [40.0, 42.0], 2, "srv01/job") == value
    assert ("Warning: srv01/job: Missing sample 2, considering 0 watts." in capsys.readouterr().out) == warned


def power_bench(power: dict) -> SimpleNamespace:
    """A benchmark whose PowerConsumption metrics are <power>, by component then metric."""
    return SimpleNamespace(get_monitoring_metric=lambda metric_type: power)


def test_liquid_cooled():
    """The power of the components cooled by a liquid: the CPU package, the memory from turbostat or else
    the BMC, all the GPUs; the components on air, or a trace without cooling, have none."""
    power = {"CPU": {"package": "package", "Core_0": "core"}, "BMC": {"Server": "server", "Memory": "memory"}}
    gpu0, gpu1 = (SimpleNamespace(get_mean=lambda: [300.0]) for _ in range(2))
    power["GPU"] = {"GPU_0": gpu0, "GPU_1": gpu1}
    everything = {"cpu": "liquid", "memory": "liquid", "gpu": "liquid"}
    assert liquid_cooled(power_bench(power), everything) == (
        {"CPU.package": ["package"], "BMC.Memory": ["memory"], "GPU": [gpu0, gpu1]},
        [],
    )
    # all-smi registers the power of a GPU not reporting it, without any sample: it is not added up
    power["GPU"]["GPU_1"] = SimpleNamespace(get_mean=lambda: [])
    assert liquid_cooled(power_bench(power), {"gpu": "liquid"}) == ({"GPU": [gpu0]}, [])
    power["GPU"] = {"GPU_0": SimpleNamespace(get_mean=lambda: [])}
    assert liquid_cooled(power_bench(power), {"gpu": "liquid"}) == ({}, ["GPU"])
    power["CPU"]["Ram"] = "ram"
    assert liquid_cooled(power_bench(power), {"memory": "liquid"})[0] == {"CPU.Ram": ["ram"]}
    assert liquid_cooled(power_bench(power), {"cpu": "air", "memory": "air", "gpu": "air"}) == ({}, [])
    assert liquid_cooled(power_bench(power), {}) == ({}, [])


def test_liquid_cooled_missing():
    """A component cooled by a liquid whose power the benchmark does not measure."""
    bench = power_bench({"BMC": {"Server": "server"}})
    assert liquid_cooled(bench, {"cpu": "liquid", "memory": "liquid", "gpu": "liquid"}) == (
        {},
        ["CPU/package", "CPU/Ram or BMC/Memory", "GPU"],
    )
