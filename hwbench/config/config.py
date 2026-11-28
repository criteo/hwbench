from __future__ import annotations

import configparser
import importlib
import os
import pathlib
import re
import shutil
from typing import Any

from hwbench.bench.engine import EngineBase, Resource
from hwbench.environment import hardware as env_hw
from hwbench.utils import helpers as h

from . import config_helpers, config_syntax


class Config:
    # The copy of the job file given with -j, in the output directory
    JOB_FILE = "job_file.conf"

    # Keywords renamed across versions: old name -> new name.
    # Kept so configuration files still using the old names get a clear
    # migration message instead of a generic "invalid keyword" error.
    RENAMED_KEYWORDS = {
        "hosting_cpu_cores": "selected_cpus",
        "hosting_cpu_cores_scaling": "selected_cpus_scaling",
    }

    def __init__(self, jobs_file: str):
        self.jobs_file = jobs_file
        if not os.path.isfile(self.jobs_file):
            h.fatal(f"File '{self.jobs_file}' does not exists.")

        # Ensure default options from the configuration file
        default_parameters = {
            "runtime": "60",
            "monitor": "none",
            "stressor_range": "1",
            "stressor_range_scaling": "plus_1",
            "selected_cpus": "none",
            "selected_cpus_scaling": "iterate",
            "selected_gpus": "all",
            "selected_gpus_scaling": "none",
            "engine_module_parameter_base": "",
            "skip_method": "bypass",
            "sync_start": "none",
        }
        self.jobs_config = configparser.RawConfigParser(default_section="global", defaults=default_parameters)
        self.jobs_config.read(self.jobs_file)

    def save(self, out_dir: pathlib.Path) -> None:
        """Copy the job file, as written, in the output directory, to run the same jobs again."""
        out_file = out_dir.joinpath(self.JOB_FILE)
        try:
            shutil.copyfile(self.jobs_file, out_file)
        except OSError as e:
            h.fatal(f"Cannot save the job file '{self.jobs_file}' as '{out_file}': {e}")

    def to_dict(self) -> dict:
        output_dict = dict()
        for section in self.jobs_config.sections():
            items = self.jobs_config.items(section)
            output_dict[section] = dict(items)
        return output_dict

    def set_hardware(self, hardware: env_hw.Hardware):
        self.hardware = hardware

    def get_hardware(self) -> env_hw.Hardware:
        if self.hardware is None:
            raise AttributeError("Hardware has not been previously set")
        return self.hardware

    def get_sections(self) -> list[str]:
        """Return all sections of a config file."""
        return self.jobs_config.sections()

    def get_section(self, section_name) -> configparser.SectionProxy:
        """Return one section of a config file"""
        return self.jobs_config[section_name]

    def get_valid_keywords(self) -> list[str]:
        """Return the list of valid keywords."""
        return [
            "runtime",
            "monitor",
            "engine",
            "engine_module",
            "engine_module_parameter",
            "engine_module_parameter_base",
            "stressor_range",
            "stressor_range_scaling",
            "selected_cpus",
            "selected_cpus_scaling",
            "selected_gpus",
            "selected_gpus_scaling",
            "thermal_start",
            "fans_start",
            "skip_method",
            "sync_start",
        ]

    def get_directive(self, section_name, directive) -> str:
        """Return one directive of a section."""
        return self.get_section(section_name)[directive].lower()

    def get_runtime(self, section_name) -> int:
        """Return the runtime value of a section."""
        return int(self.get_directive(section_name, "runtime"))

    def get_monitor(self, section_name) -> str:
        """Return the monitor value of a section."""
        return self.get_directive(section_name, "monitor")

    def get_engine(self, section_name) -> str:
        """Return the engine value of a section."""
        return self.get_directive(section_name, "engine")

    def load_engine(self, engine_name) -> EngineBase:
        """Return the engine from <engine_name> type."""
        module = importlib.import_module(f"..engines.{engine_name}", package="hwbench.engines")
        return module.Engine()

    def get_engine_module(self, section_name) -> str:
        """Return the engine module name of a section."""
        # If no engine_module is defined, considering the engine name
        try:
            engine_module = self.get_directive(section_name, "engine_module")
        except KeyError:
            engine_module = self.get_engine(section_name)
        return engine_module

    def get_engine_module_parameter(self, section_name) -> list[str]:
        """Return the engine module parameter name of a section."""
        # If no engine_module_parameter is defined, considering the engine_module name
        try:
            engine_module_parameter = self.get_directive(section_name, "engine_module_parameter")
        except KeyError:
            engine_module_parameter = self.get_engine_module(section_name)
        return self.parse_range(engine_module_parameter)

    def get_engine_module_parameter_base(self, section_name) -> str:
        """Return the engine module parameter base."""
        return self.get_directive(section_name, "engine_module_parameter_base")

    def get_stressor_range(self, section_name) -> list[str]:
        """Return the stressor range of a section."""
        return self.parse_range(self.get_directive(section_name, "stressor_range"))

    def get_stressor_range_scaling(self, section_name) -> str:
        """Return the stressor range scaling of a section."""
        return self.get_directive(section_name, "stressor_range_scaling")

    def get_selected_cpus(self, section_name) -> list[str]:
        """Return the selected cpus of a section."""

        def get_cores_from_quadrant(quadrant):
            """Return the core list for a quadrant"""
            core_list = self.hardware.get_cpu().get_cores_in_quadrant(int(quadrant))
            if not core_list:
                h.fatal(f"Quadrant {quadrant} does not exists")
            return core_list

        def get_cores_from_domain(domain):
            """Return the core list for a particular numa domain name"""
            core_list = self.hardware.get_cpu().get_logical_cores_in_numa_domain(int(domain))
            if not core_list:
                h.fatal(f"NUMA domain {domain} does not exists")
            return core_list

        # The list each-core walks, read on the first core<x> value for all the others
        physical_cores: list[list[int]] = []

        def get_physical_cores(core):
            """Return the cores list for a particular physical core, numbered as each-core lists them"""
            if not physical_cores:
                physical_cores.extend(config_helpers.physical_cores(self.hardware))
            if int(core) >= len(physical_cores):
                h.fatal(f"CPU: Physical core {core} does not exists")
            return physical_cores[int(core)]

        sc = self.get_directive(section_name, "selected_cpus")

        # Let's replace 'all' special keyword if any
        all = re.findall("all", sc)
        if all:
            sc = sc.replace("all", f"0-{self.hardware.get_cpu().get_logical_cores_count() - 1}")

        # Let's replace helpers if any
        helper_used = False
        for helper in config_helpers.HELPERS:
            while helper in sc:
                helper_used = True
                helper_function = getattr(config_helpers, helper.replace("-", "_"))
                sc = sc.replace(helper, helper_function(self.hardware), 1)

        # If sc has some numa domains, lets expand them.
        # Let's search if there is any numa keyword
        resources = re.findall(r"(quadrant|numa|core)([0-9-,]+)", sc)

        if resources:
            if self.hardware is None:
                h.fatal("Incorrect hardware init")

            for resource_name, resource in resources:
                cpus = ""
                ints = []
                # reuse the same parse_range function for a consistent syntax
                for value in self.parse_range(resource):
                    resource_function = None
                    if resource_name == "quadrant":
                        resource_function = get_cores_from_quadrant
                    elif resource_name == "numa":
                        resource_function = get_cores_from_domain
                    else:
                        resource_function = get_physical_cores
                    ints += resource_function(value)

                # Let's build the list of cpu for the selected numa domains
                cpus = ",".join(str(e) for e in sorted(ints))
                # Replace only the matched domain by the list of cpus
                sc = sc.replace(f"{resource_name}{resource}", cpus, 1)

        resources = re.findall(r"(all|quadrant.*|numa.*|core.*)", sc)
        if resources:
            h.fatal(f"The following keywords, didn't get processed ! : {resources}")
        selected_cpus = self.parse_range(sc)
        # A helper describes groups: when it gives a single one, like each-numa on a
        # single NUMA domain, keep it as a group instead of a list of cpus to walk one by one
        if helper_used and selected_cpus and not isinstance(selected_cpus[0], list):
            selected_cpus = [selected_cpus]
        return selected_cpus

    def get_selected_cpus_scaling(self, section_name) -> str:
        """Return the selected cpus scaling of a section."""
        return self.get_directive(section_name, "selected_cpus_scaling")

    def uses(self, section_name, resource: Resource) -> bool:
        """Return whether the benchmarks of a section load a kind of component."""
        return resource in self.load_engine(self.get_engine(section_name)).resources

    def get_selected_gpus(self, section_name) -> list[Any]:
        """Return the selected gpus of a section, a list of GPUs or a list of groups."""
        detected = self.hardware.get_gpus()
        sg = self.get_directive(section_name, "selected_gpus")
        # 'all' is every detected GPU, written as a hand-written list would be
        sg = sg.replace("all", ",".join(str(gpu) for gpu in detected))
        selected_gpus = self.parse_range(sg) if sg else []
        for group in selected_gpus:
            for gpu in group if isinstance(group, list) else [group]:
                if gpu not in detected:
                    h.fatal(f"GPU {gpu} does not exist, detected GPUs are {detected}")
        return selected_gpus

    def get_selected_gpus_scaling(self, section_name) -> str:
        """Return the selected gpus scaling of a section."""
        return self.get_directive(section_name, "selected_gpus_scaling")

    def get_skip_method(self, section_name) -> str:
        """Return the skipping method of a section."""
        return self.get_directive(section_name, "skip_method")

    def get_sync_start(self, section_name) -> str:
        """Return the sync_start method of a section."""
        return self.get_directive(section_name, "sync_start")

    def is_valid_keyword(self, keyword) -> bool:
        """Return if a keyword is valid"""
        return keyword in self.get_valid_keywords()

    def validate_sections(self):
        """Validates all sections of a config file."""
        for section_name in self.get_sections():
            self.validate_section(section_name)

    def validate_section(self, section_name):
        """Validate <section_name> section of a config file."""
        section = self.get_section(section_name)
        try:
            current_engine = self.load_engine(self.get_engine(section_name))
        except Exception:
            h.fatal(f"Job {section_name}: invalid or no engine specified")
        for required_custom_parameter in current_engine.custom_parameters_required:
            if required_custom_parameter not in section:
                h.fatal(f'Job {section_name}: missing required custom parameter "{required_custom_parameter}"')

        # A scaling keyword is validated against the value of the keyword it scales:
        # visit it last, whatever the order of the job file or the [global] inheritance
        for directive in sorted(section, key=lambda directive: directive.endswith("_scaling")):
            if directive in self.RENAMED_KEYWORDS:
                h.fatal(
                    f"Job {section_name}: keyword '{directive}' has been renamed to "
                    f"'{self.RENAMED_KEYWORDS[directive]}', please update your configuration"
                )
            if not self.is_valid_keyword(directive) and current_engine:
                if directive in current_engine.custom_parameters_validators:
                    message = current_engine.custom_parameters_validators[directive](
                        self.get_section(section_name)[directive]
                    )
                    if message:
                        h.fatal(f"Job {section_name}: keyword {directive}: {message}")
                    # An engine custom parameter has no validate_<directive> in
                    # config_syntax; move on to the next directive instead of
                    # returning, which would leave the remaining ones unvalidated.
                    continue
                else:
                    h.fatal(f"Job {section_name}: invalid keyword {directive}")
            # Execute the validations_<function> from config_syntax file
            # It will validate the syntax of this particular function.
            # An invalid syntax is fatal and halts the program
            validate_function = getattr(config_syntax, f"validate_{directive}")
            message = validate_function(self, section_name, self.get_section(section_name)[directive])
            if message:
                h.fatal(f"Job {section_name}: keyword {directive}: {message}")

    def get_config(self) -> configparser.RawConfigParser:
        """Return the configuration object."""
        return self.jobs_config

    def parse_range(self, input: str) -> list[Any]:
        """A function to parse the range syntax from a configuration directive."""
        return h.parse_range(input)
