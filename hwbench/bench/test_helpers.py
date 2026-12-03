import pathlib
import tempfile

import pytest

from hwbench.config import config_helpers, config_syntax

from . import test_benchmarks_common as tbc


class TestHelpers(tbc.TestCommon):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.load_mocked_hardware(
            cpucores="./hwbench/tests/parsing/cpu_cores/v2321",
            cpuinfo="./hwbench/tests/parsing/cpu_info/v2321",
            numa="./hwbench/tests/parsing/numa/8domainsllc",
        )
        self.load_benches("./hwbench/config/helpers.conf")
        self.parse_jobs_config()

    def test_helpers(self):
        """Testing helper functions."""

        # each-core with a curve scaling
        ## For a 64 core cpu, we must have 9 jobs created
        ## Each of them must have the number of logical cores listed below
        logical_cores = [2, 4, 6, 8, 16, 32, 64, 96, 128]
        assert self.get_benches().count_benchmarks() == 9
        for job in range(0, 9):
            assert self.bench_name(job) == "curve"
            assert len(self.get_bench_parameters(job).get_pinned_cpu()) == logical_cores[job]


class TestHelpers_CPUSTORAGE(tbc.TestCommon):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.load_mocked_hardware(
            cpucores="./hwbench/tests/parsing/cpu_cores/cpustorage",
            cpuinfo="./hwbench/tests/parsing/cpu_info/cpustorage",
            numa="./hwbench/tests/parsing/numa/2domains",
        )
        self.load_benches("./hwbench/config/helpers.conf")
        self.parse_jobs_config()

    def test_helpers(self):
        """Testing helper functions."""

        # each-core with a curve scaling
        ## For a dual socket 18 cores cpu, we must have 9 jobs created
        ## Each of them must have the number of logical cores listed below
        logical_cores = [2, 4, 6, 8, 16, 32, 36, 64, 72]
        assert self.get_benches().count_benchmarks() == 9
        for job in range(0, 9):
            assert self.bench_name(job) == "curve"
            assert len(self.get_bench_parameters(job).get_pinned_cpu()) == logical_cores[job]

    def test_socket(self):
        """Each logical cpu belongs to the socket of its physical core."""
        cpu = self.hw.get_cpu()
        assert cpu.get_socket(0) == 0
        assert cpu.get_socket(53) == 0
        assert cpu.get_socket(18) == 1
        assert cpu.get_socket(71) == 1
        assert cpu.get_socket(72) is None


class TestHelpersImpossible(tbc.TestCommon):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.load_mocked_hardware(
            cpucores="./hwbench/tests/parsing/cpu_cores/v2321",
            cpuinfo="./hwbench/tests/parsing/cpu_info/v2321",
            numa="./hwbench/tests/parsing/numa/8domainsllc",
        )
        self.load_benches("./hwbench/config/helpers_fail.conf")

    def test_helpers_impossible(self):
        """Testing impossible helper usecase."""

        with pytest.raises(SystemExit):
            self.parse_jobs_config()


class TestHelpers_Each(tbc.TestCommon):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.load_mocked_hardware(
            cpucores="./hwbench/tests/parsing/cpu_cores/v2321",
            cpuinfo="./hwbench/tests/parsing/cpu_info/v2321",
            numa="./hwbench/tests/parsing/numa/8domainsllc",
        )
        self.load_benches("./hwbench/config/each.conf")
        self.parse_jobs_config()

    def pinnings(self, job: str) -> list:
        return [
            bench.get_parameters().get_pinned_cpu()
            for bench in self.get_benches().get_benchmarks()
            if bench.get_parameters().get_name() == job
        ]

    def test_each(self):
        """each-core, each-numa and each-quadrant give one group per item of the topology."""
        # 64 physical cores, core n owning logical cpus n and n+64
        assert self.pinnings("each_core") == [[core, core + 64] for core in range(64)]
        # 8 NUMA domains of 8 physical cores
        numa = [
            list(range(8 * domain, 8 * domain + 8)) + list(range(64 + 8 * domain, 72 + 8 * domain))
            for domain in range(8)
        ]
        assert self.pinnings("each_numa") == numa
        # 4 quadrants of 2 NUMA domains
        assert self.pinnings("each_quadrant") == [
            sorted(numa[2 * quadrant] + numa[2 * quadrant + 1]) for quadrant in range(4)
        ]

    def test_each_numa_plus_1(self):
        """each-numa with a plus_1 scaling adds one NUMA domain at each step."""
        steps = self.pinnings("each_numa_plus_1")
        assert len(steps) == 8
        numa = self.pinnings("each_numa")
        assert steps == [sorted(sum(numa[: step + 1], [])) for step in range(8)]

    def test_each_core_curve(self):
        """each-core with a curve scaling gives a scaling curve of physical cores."""
        assert [len(pinning) // 2 for pinning in self.pinnings("each_core_curve")] == [1, 2, 3, 4, 8, 16, 32, 48, 64]

    def test_curve_needs_groups(self):
        """A curve over a single group written by hand has nothing to accumulate."""
        self.load_benches("./hwbench/config/curve_fail.conf")
        with pytest.raises(SystemExit):
            self.parse_jobs_config()

    def test_removed_helpers(self):
        """numa-simple and simple are rejected with the way to write the same selection."""
        config = self.get_jobs_config()
        message = config_syntax.validate_selected_cpus(config, "each_numa", "numa-simple")
        assert message == "numa-simple was removed, use selected_cpus=each-numa with selected_cpus_scaling=plus_1"
        message = config_syntax.validate_selected_cpus(config, "each_numa", "simple")
        assert message == "simple was removed, use selected_cpus=each-core with selected_cpus_scaling=curve"

    def test_groups_without_cpus(self):
        """A resource without cpus, like a memory-only NUMA node, is not a group."""
        assert config_helpers.groups([[1, 0], [], [2]]) == "0,1 2"
        with pytest.raises(SystemExit):
            config_helpers.groups([[], []])

    def assert_validated_first(self, tmp_path, global_keywords, job_keywords, message):
        """The job file stops on message, the keyword of the job being validated in the order it is written."""
        job_file = pathlib.Path(tmp_path) / "scaling_first.conf"
        job_file.write_text(
            f"[global]\nruntime=1\nmonitor=none\nengine=sleep\nstressor_range=auto\n{global_keywords}\n"
            f"[job]\n{job_keywords}\n"
        )
        self.load_benches(str(job_file))
        with self.assertLogs(level="ERROR") as logs, pytest.raises(SystemExit):
            self.parse_jobs_config()
        assert message in logs.output[0]

    def test_scaling_written_first(self):
        """selected_cpus is validated before its scaling, whatever the order of the job file."""
        with tempfile.TemporaryDirectory() as tmp_path:
            for selected_cpus, message in [
                ("simple", "keyword selected_cpus: simple was removed"),
                ("numa-simple", "keyword selected_cpus: numa-simple was removed"),
                ("1-2-3", "keyword selected_cpus: Unhandled string '1-2-3' in selected cpus"),
            ]:
                self.assert_validated_first(
                    tmp_path, "", f"selected_cpus_scaling=curve\nselected_cpus={selected_cpus}", message
                )

    def test_scaling_inherited_selected_cpus(self):
        """A selected_cpus inherited from [global] is validated before the scaling of the job."""
        with tempfile.TemporaryDirectory() as tmp_path:
            self.assert_validated_first(
                tmp_path,
                "selected_cpus=1-2-3\n",
                "selected_cpus_scaling=curve",
                "keyword selected_cpus: Unhandled string '1-2-3' in selected cpus",
            )

    def test_selected_cpus_not_cpus(self):
        """An item that is neither a cpu list nor a keyword is refused with the job, the keyword and the value
        written, instead of becoming a benchmark pinned on it."""
        with tempfile.TemporaryDirectory() as tmp_path:
            for selected_cpus, message in [
                ("foo", "Unhandled string 'foo' in selected cpus"),
                ("0-1 foo,2", "Unhandled string 'foo' in selected cpus"),
                ("numa0x", "Unhandled string 'numa0x' in selected cpus"),
                # none is only accepted alone
                ("each-corenone", "Unhandled string 'each-corenone' in selected cpus"),
                ("allnone", "Unhandled string 'allnone' in selected cpus"),
                ("0 none", "Unhandled string 'none' in selected cpus"),
                # a range is <first>-<last>
                ("-", "Unhandled string '-' in selected cpus"),
                ("1--2", "Unhandled string '1--2' in selected cpus"),
                ("0-1-2", "Unhandled string '0-1-2' in selected cpus"),
                ("0-1,", "Empty item in '0-1,'"),
                ("0-1  2-3", "Empty item in '0-1  2-3'"),
                ("numa0,", "Empty item in 'numa0,'"),
            ]:
                self.assert_validated_first(
                    tmp_path, "", f"selected_cpus={selected_cpus}", f"Job job: keyword selected_cpus: {message}"
                )

    def test_selected_cpus_helper_in_a_group(self):
        """A helper gives groups of its own: written with other items between commas, it is refused instead of
        adding them to its first or its last group."""
        with tempfile.TemporaryDirectory() as tmp_path:
            for selected_cpus, helper, group in [
                ("each-core,0", "each-core", "each-core,0"),
                ("0,each-core", "each-core", "0,each-core"),
                ("0-3 each-numa,numa0", "each-numa", "each-numa,numa0"),
                ("each-core,each-numa", "each-core", "each-core,each-numa"),
                # the group is quoted as it was written
                ("Each-Core,0", "each-core", "Each-Core,0"),
            ]:
                self.assert_validated_first(
                    tmp_path,
                    "",
                    f"selected_cpus={selected_cpus}",
                    f"Job job: keyword selected_cpus: {helper} gives its own groups, "
                    f"it cannot be written with other items in '{group}'",
                )

    def test_selected_cpus_helpers_as_groups(self):
        """A helper stays accepted alone in its group, next to other groups."""
        with tempfile.TemporaryDirectory() as tmp_path:
            job_file = pathlib.Path(tmp_path) / "groups.conf"
            job_file.write_text(
                "[global]\nruntime=1\nmonitor=none\nengine=sleep\nstressor_range=1\n"
                "[job]\nselected_cpus=each-numa 0-3 each-quadrant\n"
            )
            self.load_benches(str(job_file))
            config = self.get_jobs_config()
            config.validate_sections()
            groups = config.get_selected_cpus("job")
            assert [0, 1, 2, 3] in groups
            assert all(isinstance(group, list) for group in groups)

    def test_selected_cpus_empty(self):
        """A selected_cpus without a value is reported as such, not as an empty item of a value."""
        with tempfile.TemporaryDirectory() as tmp_path:
            self.assert_validated_first(
                tmp_path, "", "selected_cpus=", "Job job: keyword selected_cpus: selected_cpus is empty"
            )

    def test_selected_cpus_case(self):
        """The validator and get_selected_cpus() both read the value lowercased."""
        values = ["ALL", "None", "NUMA0", "Each-Core"]
        with tempfile.TemporaryDirectory() as tmp_path:
            job_file = pathlib.Path(tmp_path) / "case.conf"
            job_file.write_text(
                "[global]\nruntime=1\nmonitor=none\nengine=sleep\nstressor_range=1\n"
                + "".join(
                    f"[upper{i}]\nselected_cpus={v}\n[lower{i}]\nselected_cpus={v.lower()}\n"
                    for i, v in enumerate(values)
                )
            )
            self.load_benches(str(job_file))
            config = self.get_jobs_config()
            config.validate_sections()
            for index in range(len(values)):
                assert config.get_selected_cpus(f"upper{index}") == config.get_selected_cpus(f"lower{index}")


class TestHelpers_EachSingleNumaDomain(tbc.TestCommon):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The AMD EPYC 8534P set with a single NUMA domain (NPS1)
        self.load_mocked_hardware(
            cpucores="./hwbench/tests/parsing/cpu_cores/v2321",
            cpuinfo="./hwbench/tests/parsing/cpu_info/v2321",
            numa="./hwbench/tests/parsing/numa/1domain",
        )
        self.load_benches("./hwbench/config/each.conf")
        self.parse_jobs_config()

    def test_each_numa_single_domain(self):
        """A single NUMA domain gives a single benchmark on it, not one per cpu."""
        pinnings = [
            bench.get_parameters().get_pinned_cpu()
            for bench in self.get_benches().get_benchmarks()
            if bench.get_parameters().get_name() == "each_numa"
        ]
        assert pinnings == [list(range(128))]
        # plus_1 on a single group is a single step too
        steps = [
            bench.get_parameters().get_pinned_cpu()
            for bench in self.get_benches().get_benchmarks()
            if bench.get_parameters().get_name() == "each_numa_plus_1"
        ]
        assert steps == [list(range(128))]


class TestHelpers_EachCPUSTORAGE(tbc.TestCommon):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # A dual socket Intel Xeon Gold 6240, 18 cores per socket
        self.load_mocked_hardware(
            cpucores="./hwbench/tests/parsing/cpu_cores/cpustorage",
            cpuinfo="./hwbench/tests/parsing/cpu_info/cpustorage",
            numa="./hwbench/tests/parsing/numa/2domains",
        )
        self.load_benches("./hwbench/config/each.conf")
        self.parse_jobs_config()

    def pinnings(self, job: str) -> list:
        return [
            bench.get_parameters().get_pinned_cpu()
            for bench in self.get_benches().get_benchmarks()
            if bench.get_parameters().get_name() == job
        ]

    def test_each_core_curve(self):
        """The curve steps on the end of the first socket."""
        assert [len(pinning) // 2 for pinning in self.pinnings("each_core_curve")] == [1, 2, 3, 4, 8, 16, 18, 32, 36]
