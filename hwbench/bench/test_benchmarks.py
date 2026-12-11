import dataclasses
import pathlib
from functools import reduce
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from hwbench.bench.benchmark import ExternalBench
from hwbench.bench.monitoring_structs import MonitoringContextKeys

from . import test_benchmarks_common as tbc


class TestParse(tbc.TestCommon):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # We need to patch list_module_parameters() function
        # to avoid considering the local stress-ng binary
        with patch("hwbench.engines.stressng_cpu.EngineModuleCpu.list_module_parameters") as p:
            p.return_value = (
                pathlib.Path("hwbench/tests/parsing/stressngmethods/v17/stdout").read_bytes().split(b":", 1)
            )
            self.load_mocked_hardware(
                cpucores="hwbench/tests/parsing/cpu_cores/v2321",
                cpuinfo="hwbench/tests/parsing/cpu_info/v2321",
                numa="hwbench/tests/parsing/numa/8domainsllc",
            )
            self.load_benches("./hwbench/config/sample.ini")
            self.parse_jobs_config()

    def test_parsing(self):
        assert self.benches.count_benchmarks() == 287
        assert self.benches.count_jobs() == 10
        assert self.benches.runtime() == 305

        # Checking if each jobs as the right number of subjobs
        self.assert_job(0, "check_1_core_int8_perf", "cpu", "int8")
        self.assert_job(1, "check_1_core_int8_float_perf", "cpu", "int8")
        self.assert_job(2, "check_1_core_int8_float_perf", "cpu", "float")
        self.assert_job(3, "check_1_core_qsort_perf", "qsort")

        # Checking if the first 64 jobs are check_all_cores_int8_perf
        for job in range(4, 68):
            self.assert_job(job, "check_all_cores_int8_perf", "cpu", "int8")

        # Checking if remaining jobs are int8_8cores_16stressors
        for job in range(68, 196):
            self.assert_job(job, "int8_8cores_16stressors", "cpu", "int8")

        for job in range(196, 199):
            self.assert_job(job, "check_physical_core_int8_perf", "cpu", "int8")
            # Ensure the auto syntax updated the number of engine instances
            instances = 4 if job == 198 else 2
            assert self.get_bench_parameters(job).get_engine_instances_count() == instances

        group_count = 0
        for job in range(199, 203):
            group_count += 2
            self.assert_job(job, "check_physical_core_scale_plus_1_int8_perf", "cpu", "int8")
            assert self.get_bench_parameters(job).get_engine_instances_count() == group_count
            assert len(self.get_bench_parameters(job).get_pinned_cpu()) == group_count

        emp_all = self.get_benches().get_benchmarks()[203].get_enginemodule().get_module_parameters()
        emp_all.reverse()
        for job in range(203, 285):
            self.assert_job(job, "run_all_stressng_cpu", "cpu", emp_all.pop())

        assert self.get_bench_parameters(285).get_pinned_cpu() == list(range(0, 128))

        # Checking if the last job is sleep
        self.assert_job(-1, "sleep", "sleep")

    def test_overlapping_groups_are_merged_once(self):
        """A cpu shared by two merged groups is pinned, and loaded, once."""
        with patch("hwbench.engines.stressng_cpu.EngineModuleCpu.list_module_parameters") as p:
            p.return_value = (
                pathlib.Path("hwbench/tests/parsing/stressngmethods/v17/stdout").read_bytes().split(b":", 1)
            )
            self.load_benches("./hwbench/config/overlap.ini")
            self.parse_jobs_config()
        assert self.benches.count_benchmarks() == 1
        assert self.get_bench_parameters(0).get_pinned_cpu() == [0, 1, 2, 3, 4, 5]
        assert self.get_bench_parameters(0).get_engine_instances_count() == 6

    def test_monitoring(self):
        """Test if at least one benchmark needs monitoring."""
        # This jobs_config file needs monitoring
        assert self.benches.need_monitoring()
        monitoring = self.benches.get_monitoring()

        def get_monitoring_members(metric: MonitoringContextKeys):
            if monitoring is None:
                return [0]
            data = dataclasses.asdict(monitoring.turbostat.monitoring_contexts)[str(metric)]
            return reduce(lambda acc, x: acc + len(x), data.values(), 0)

        # Data is from a 64 cores CPU
        assert get_monitoring_members(MonitoringContextKeys.Freq) == 64
        # Cores + package: turbostat is initialized in its own contexts, see monitoring.until_ready()
        assert get_monitoring_members(MonitoringContextKeys.PowerConsumption) == 65

    def test_engine_version(self):
        """Each result reports the release of its engine."""
        with patch("hwbench.bench.engine.subprocess.run") as run:
            run.return_value.stdout = b"stress-ng, version 0.17.06 (gcc 13.2, x86_64 Linux 6.8.0)\n"
            assert self.get_benches().get_benchmarks()[4].format_results()["engine_version"] == "0.17.06"
        assert run.call_args.args[0] == ["stress-ng", "--version"]

    def test_stream_short(self):
        with patch("hwbench.engines.stressng_cpu.EngineModuleCpu.list_module_parameters") as p:
            p.return_value = (
                pathlib.Path("./hwbench/tests/parsing/stressngmethods/v17/stdout").read_bytes().split(b":", 1)
            )
            self.load_benches("./hwbench/config/stream.ini")
            assert self.get_jobs_config().get_config().getint("global", "runtime") == 5
            self.get_jobs_config().get_config().set("global", "runtime", "2")
            with pytest.raises(SystemExit):
                self.parse_jobs_config()
            # This jobs_config file doesn't need monitoring
            assert self.benches.need_monitoring() is False


class InterruptedBench(ExternalBench):
    """A benchmark whose command is never run: External.run() is patched."""

    name = "interrupted"
    parse_cmd = parse_version = run_cmd = run_cmd_version = None  # type: ignore[assignment]


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, RuntimeError])
def test_benchmark_interrupted(interruption):
    """The monitoring of a benchmark interrupted, like by a Ctrl-C, or failing, is aborted."""
    monitoring = MagicMock()
    bench = InterruptedBench.__new__(InterruptedBench)
    bench.monitoring = True
    bench.skip = False
    bench.parameters = SimpleNamespace(get_monitoring=lambda: monitoring)
    with (
        patch.object(ExternalBench, "pre_run"),
        patch("hwbench.utils.external.External.run", side_effect=interruption),
        pytest.raises(interruption),
    ):
        bench.run()
    monitoring.abort.assert_called_once_with()
