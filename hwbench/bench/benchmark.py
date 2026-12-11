import dataclasses
import time
from typing import Any

from hwbench.utils import helpers as h
from hwbench.utils.external import External

from .engine import EngineModuleBase
from .monitoring_structs import MONITORING_PRECISION_S
from .parameters import BenchmarkParameters


class Benchmark:
    """Class to define a benchmark."""

    def __init__(
        self,
        job_number: int,
        enginemodule: EngineModuleBase,
        parameters: BenchmarkParameters,
    ):
        self.job_number = job_number
        self.enginemodule = enginemodule
        self.parameters = parameters
        self.parameters.set_benchmark(self)

    def get_enginemodule(self) -> EngineModuleBase:
        return self.enginemodule

    def get_parameters(self) -> BenchmarkParameters:
        return self.parameters

    def get_job_number(self) -> int:
        return self.job_number

    def format_results(self) -> dict[str, Any]:
        """Format the default result content to be padded with performance results."""
        engine = self.get_enginemodule().get_engine()
        return {
            "engine": engine.get_name(),
            # Read before the run, so that spike and a skipped benchmark, which do not run
            # the version command, report it too
            "engine_version": engine.read_version(),
            "engine_module": self.get_enginemodule().get_name(),
            "engine_module_parameter": self.parameters.get_engine_module_parameter(),
            "engine_module_parameter_base": self.parameters.get_engine_module_parameter_base(),
            "custom_parameters": self.parameters.get_custom_parameters(),
            "timeout": self.parameters.get_runtime(),
            "cpu_pin": self.parameters.get_pinned_cpu(),
            "gpu_pin": self.parameters.get_pinned_gpus(),
            "workers": self.parameters.get_engine_instances_count(),
            "job_number": self.get_job_number(),
            "job_name": self.parameters.get_name(),
        }

    def validate_parameters(self):
        """Verify that the benchmark parameters are correct at instantiation time.
        Returns empty string if OK, or an error message"""
        e = self.get_enginemodule()
        p = self.get_parameters()
        error = e.validate_module_parameters(p)
        if error:
            h.fatal(f"Unsupported parameter for {e.get_engine().get_name()}/{e.get_name()}: {error}")

    def run(self):
        e = self.get_enginemodule()
        p = self.get_parameters()
        # Extract the common result output
        p.set_result_format(self.format_results())
        # Execute the engine module
        return e.run(p)

    def need_monitoring(self):
        """Return True if this benchmark requires monitoring."""
        return self.get_parameters().get_monitoring_config() != "none"


class ExternalBench(External):
    def __init__(self, engine_module: EngineModuleBase, parameters: BenchmarkParameters):
        super().__init__(parameters.out_dir)
        self.monitoring = False
        if parameters.get_monitoring_config() == "all":
            self.monitoring = True
        self.runtime = parameters.get_runtime()
        self.parameters = parameters
        self.engine_module = engine_module
        self.skip = False

    @property
    def output_basename(self) -> str:
        # Prefix the output files with the per-benchmark id used as the
        # results.json key (get_name_with_position()). A single job expands via
        # the scaling matrix (hosting_cpu_cores_scaling / stressor_range) into
        # many runs that share the same engine `name`; without this prefix they
        # all write into the same out_dir under the same filenames and only the
        # last iteration survives.
        return f"{self.parameters.get_name_with_position()}_{self.name}"

    def get_taskset(self, args):
        # Let's pin the CPU if needed
        if self.parameters.get_pinned_cpu():
            if isinstance(self.parameters.get_pinned_cpu(), list):
                cpu_list = ",".join([str(cpu) for cpu in self.parameters.get_pinned_cpu()])
                args.insert(0, f"{cpu_list}")
            else:
                args.insert(0, f"{self.parameters.get_pinned_cpu()}")
            args.insert(0, "-c")
            args.insert(0, "taskset")
        return args

    def fully_skipped_job(self) -> bool:
        """A method to know if the job should be fully skipped."""
        if not self.skip:
            return False

        if self.parameters.get_skip_method() == "wait":  # noqa: SIM103
            # The job is skipped but we were asked to make a no-op run
            return False

        return True

    def pre_run(self):
        status = ""
        if self.skip:
            status = " : skipped"
            if not self.fully_skipped_job():
                status += " with wait method"
        if self.monitoring and not self.fully_skipped_job():
            # Start turbostat in background before monitoring begins
            self.parameters.get_monitoring().preup(precision_s=MONITORING_PRECISION_S)
            # Start the monitoring in background
            # It runs the same amount of time as the benchmark
            self.parameters.get_monitoring().monitor(MONITORING_PRECISION_S, 5, self.parameters.get_runtime())
        p = self.parameters
        cpu_location = ""
        if p.get_pinned_cpu():
            if isinstance(p.get_pinned_cpu(), (int, str)):
                cpu_location = f" pinned on CPU {p.get_pinned_cpu():3d}"
            elif isinstance(p.get_pinned_cpu(), list):
                cpu_location = f" pinned on CPU [{h.cpu_list_to_range(p.get_pinned_cpu())}]"
            else:
                h.fatal(f"Unsupported get_pinned_cpu() format :{type(p.get_pinned_cpu())}")

        gpu_location = ""
        if p.get_pinned_gpus():
            gpu_location = f" on GPU [{h.cpu_list_to_range(p.get_pinned_gpus())}]"

        monitoring = ""
        if self.parameters.get_monitoring():
            monitoring = "(M)"
        print(
            f"[{p.get_name_with_position()}] {self.engine_module.get_full_name(p.get_engine_module_parameter())}"
            f"{monitoring}: "
            f"{p.get_engine_instances_count():3d} stressor{cpu_location}{gpu_location} for {p.get_runtime()}s{status}"
        )

    def post_run(self, run):
        if self.monitoring and not self.fully_skipped_job():
            run["monitoring"] = dataclasses.asdict(self.parameters.get_monitoring().get_monitor_metrics())
            # Stop turbostat after monitoring completes
            self.parameters.get_monitoring().predown()
        return run

    def empty_result(self):
        """A method to report empty results"""
        raise NotImplementedError

    def run(self):
        try:
            # Prepre the run
            self.pre_run()

            if not self.skip:
                # Run the benchmark
                run = super().run()
            else:
                # We'll return empty results, benchmark is not even called
                run = self.parameters.get_result_format() | self.empty_result()

                # But if we were asked to wait, let's sleep the same amount of time
                # as the original benchmark
                if not self.fully_skipped_job():
                    time.sleep(self.parameters.get_runtime())
        except BaseException:
            # Interrupted, like by a Ctrl-C, or failed: the monitoring started by pre_run() is stopped
            if self.monitoring and not self.fully_skipped_job():
                self.parameters.get_monitoring().abort()
            raise

        # Clean the run
        return self.post_run(run)
