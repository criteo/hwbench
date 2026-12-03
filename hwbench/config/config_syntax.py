import re

from hwbench.bench import scaling
from hwbench.bench.engine import Resource
from hwbench.utils import helpers as h

from . import config_helpers


def validate_runtime(config, section_name, value) -> str:
    """Validate the runtime syntax."""
    if not value.isnumeric():
        return f"{value} is not a numeric value"
    return ""


def validate_monitor(config, section_name, value) -> str:
    """Validate the monitor syntax."""
    if value not in ["all", "none"]:
        return f"{value} is not a valid monitoring value"
    return ""


def validate_engine(config, section_name, value) -> str:
    """Validate the engine syntax."""
    try:
        engine = config.load_engine(value)
    except ModuleNotFoundError:
        return f'Unknown "{value}" engine'
    assert engine.get_name() == value
    return ""


def validate_engine_module(config, section_name, value) -> str:
    """Validate the engine module syntax."""
    try:
        engine = config.load_engine(config.get_engine(section_name))
        engine.init()
    except ModuleNotFoundError:
        return f'Unknown "{value}" engine'
    if not engine.module_exists(value):
        return f"engine_module {value} does not exist"
    engine_module = engine.get_module(value)
    assert engine_module.get_name() == value
    return ""


def validate_engine_module_parameter(config, section_name, value) -> str:
    """Validate the engine module parameter syntax."""
    try:
        engine = config.load_engine(config.get_engine(section_name))
        engine.init()
    except ModuleNotFoundError:
        return f'Unknown "{value}" engine'
    engine_module_name = config.get_engine_module(section_name)
    assert engine.module_exists(engine_module_name)
    engine_module = engine.get_module(engine_module_name)
    # An empty item is reported here, naming the engine, before parse_range() refuses it without
    if h.has_empty_item(value):
        return f"Engine {engine.get_name()}: empty module parameter in '{value}'"
    for emp in config.parse_range(value):
        if emp not in engine_module.get_module_parameters(special_keywords=True):
            return f"Engine {engine.get_name()}: {emp} module parameter does not exists"
    return ""


def validate_engine_module_parameter_base(config, section_name, value) -> str:
    """Validate the engine module parameter base syntax."""
    return ""


def validate_stressor_range(config, section_name, value) -> str:
    """Validate the stressor range syntax."""
    return ""


def validate_stressor_range_scaling(config, section_name, value) -> str:
    """Validate the stressor range scaling syntax, against the stressor counts of the job."""
    try:
        scaling.scaling("stressor_range_scaling", value, config.get_stressor_range(section_name))
    except ValueError as error:
        return str(error)
    return ""


def validate_selected_cpus(config, section_name, value) -> str:
    """Validate the selected cpus syntax."""
    # The concept here is to check each item, between the spaces and the commas, against the
    # keywords and the cpu lists we know. The first unhandled item is reported.
    if isinstance(value, str):
        if not value:
            return "selected_cpus is empty"
        if value.isnumeric():
            return ""
        else:
            # get_selected_cpus() reads the value lowercased too, through get_directive()
            written, value = value, value.lower()
            if value == "none":
                return ""
            # Removed helpers are rejected first, with the way to write the same selection
            for removed, replacement in config_helpers.REMOVED_HELPERS.items():
                if removed in value:
                    return f"{removed} was removed, use {replacement}"
            if h.has_empty_item(value):
                return f"Empty item in '{written}': two separators follow each other, or one starts or ends the value"
            for group, written_group in zip(value.split(" "), written.split(" ")):
                items = group.split(",")
                for item in items:
                    # A helper gives groups of its own: it cannot be an item of a group written by hand
                    if item in config_helpers.HELPERS and len(items) > 1:
                        return (
                            f"{item} gives its own groups, it cannot be written with other items in '{written_group}'"
                        )
                    # A resource keyword is followed by a number or a range, written as a cpu list
                    if item not in [*config_helpers.HELPERS, "all"] and not re.fullmatch(
                        r"(quadrant|numa|core)?[0-9]+(-[0-9]+)?", item
                    ):
                        return f"Unhandled string '{item}' in selected cpus"
    else:
        return f"Unhandled {value} in selected cpus"
    return ""


def validate_selected_cpus_scaling(config, section_name, value) -> str:
    """Validate the selected cpus scaling syntax, against the cpu groups of the job."""
    try:
        scaling.scaling(
            "selected_cpus_scaling", value, config.get_selected_cpus(section_name), config.get_hardware().get_cpu()
        )
    except ValueError as error:
        return str(error)
    return ""


def validate_selected_gpus(config, section_name, value) -> str:
    """Validate the selected gpus syntax."""
    # Space separated groups of GPUs, ranges of GPUs or 'all', separated by commas
    for group in value.lower().split(" "):
        for item in group.split(","):
            if item != "all" and not re.fullmatch(r"[0-9]+(-[0-9]+)?", item):
                return f"Unhandled string '{item}' in selected gpus"
    return ""


def validate_selected_gpus_scaling(config, section_name, value) -> str:
    """Validate the selected gpus scaling syntax, against the gpu groups of the job."""
    # Every job inherits the default, only the ones loading the GPUs have them resolved
    if not config.uses(section_name, Resource.GPU):
        return ""
    try:
        scaling.scaling("selected_gpus_scaling", value, config.get_selected_gpus(section_name))
    except ValueError as error:
        return str(error)
    return ""


def validate_thermal_start(config, section_name, value) -> str:
    """Validate the thermal start syntax."""
    return ""


def validate_fans_start(config, section_name, value) -> str:
    """Validate the fans start syntax."""
    return ""


def validate_skip_method(config, section_name, value) -> str:
    """Validate the skip_method syntax."""
    if value not in ["bypass", "wait"]:
        return f"{value} is not a valid skip method"
    return ""


def validate_sync_start(config, section_name, value) -> str:
    """Validate the skip_method syntax."""
    if value not in ["none", "time"]:
        return f"{value} is not a valid sync_start value"
    return ""
