from __future__ import annotations

import logging
import pathlib
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from hwbench.bench.monitoring_structs import MonitoringContexts

from .test_vendors import saved_redfish_config, vendors_tree
from .vendors.amd.amd import Amd
from .vendors.bmc import BMC
from .vendors.openbmc import OpenBMC
from .vendors.vendor import Vendor

# The Redfish dump of a powered-on Kenya, idle
KENYA_TREE = vendors_tree("Amd/Kenya")

BIOS_URL = "/redfish/v1/Systems/system/Bios"
REDFISH_TREE = {
    # The OpenBMC of a Kenya lists a system that does not exist
    "/redfish/v1/Systems": {
        "Members": [{"@odata.id": "/redfish/v1/Systems/Device"}, {"@odata.id": "/redfish/v1/Systems/system"}]
    },
    "/redfish/v1/Systems/system": {"Bios": {"@odata.id": BIOS_URL}},
    BIOS_URL: {"Attributes": {"SMTControl": "Auto"}},
}


def amd_vendor(out_dir, product_name: str | None) -> Amd:
    """Return an AMD vendor of the <product_name> platform, with a BMC."""
    dmi = SimpleNamespace(info={"sys_vendor": "AMD Corporation", "product_name": product_name}.get)
    vendor = Amd(out_dir, dmi, "hwbench/tests/mocked_environment.cfg")
    vendor.bmc = BMC(out_dir, vendor)
    return vendor


def test_save_bios_config_kenya(tmp_path):
    """The BIOS configuration of a Kenya is read from its OpenBMC, the AMI Aptio tool is not run."""
    with patch("hwbench.environment.vendors.amd.amd.Ami_Aptio") as ami_aptio:
        bios = saved_redfish_config(amd_vendor(tmp_path, "Kenya"), REDFISH_TREE, "save_bios_config")
    ami_aptio.assert_not_called()
    assert bios == {BIOS_URL: REDFISH_TREE[BIOS_URL]}


@pytest.mark.parametrize("product_name", ["Volcano", None])
def test_save_bios_config_ami_aptio(tmp_path, product_name):
    """The BIOS configuration of the other AMD platforms is read by the AMI Aptio tool."""
    vendor = amd_vendor(tmp_path, product_name)
    with (
        patch("hwbench.environment.vendors.amd.amd.Ami_Aptio") as ami_aptio,
        patch.object(BMC, "connect_redfish") as connect,
    ):
        vendor.save_bios_config()
    ami_aptio.assert_called_once_with(tmp_path)
    ami_aptio.return_value.run.assert_called_once_with()
    connect.assert_not_called()


class FakeRedfish:
    """A Redfish client answering from REDFISH_TREE, a 404 error for the other urls."""

    def get(self, url, *_args, **_kwargs):
        if url in REDFISH_TREE:
            return SimpleNamespace(status=200, dict=REDFISH_TREE[url])
        return SimpleNamespace(status=404, dict={"error": {"code": "Base.1.19.ResourceNotFound"}})


def test_bios_config_system_missing(tmp_path, caplog):
    """A system listed that does not exist is skipped, without error: it has no BIOS."""
    bmc = amd_vendor(tmp_path, "Kenya").get_bmc()
    bmc.redfish_obj = FakeRedfish()
    with caplog.at_level(logging.ERROR):
        assert bmc.get_bios_config() == {BIOS_URL: REDFISH_TREE[BIOS_URL]}
    assert caplog.text == ""


@pytest.mark.parametrize(("product_name", "openbmc"), [("Kenya", True), ("Volcano", False), (None, False)])
def test_prepare(product_name, openbmc):
    """A Kenya is monitored by the OpenBMC driver, the other AMD platforms by the generic one Vendor.prepare()
    creates."""
    dmi = SimpleNamespace(info={"sys_vendor": "AMD Corporation", "product_name": product_name}.get)
    vendor = Amd("", dmi, "hwbench/tests/mocked_environment.cfg")
    with patch.object(BMC, "run"), patch.object(Vendor, "prepare", autospec=True) as prepare:
        vendor.prepare()
    prepare.assert_called_once_with(vendor)
    assert isinstance(vendor.bmc, OpenBMC) is openbmc


def kenya_metrics() -> MonitoringContexts:
    """Return the metrics the OpenBMC driver reads from the Redfish dump of a Kenya."""
    bmc = OpenBMC(pathlib.Path(""), None)
    with patch.object(OpenBMC, "get_redfish_url", side_effect=lambda url, *_: KENYA_TREE.get(url)):
        return bmc.read_metrics(MonitoringContexts())


def test_kenya_thermals():
    """The temperatures of the HPM, the only chassis with sensors, are classified by their name, without
    physical context, and named without the HPM: the Chassis chassis holds no sensor."""
    thermals = {
        context: {metric.get_name(): metric.get_values() for metric in metrics.values()}
        for context, metrics in kenya_metrics().Thermal.items()
    }
    assert thermals == {
        "Intake": {"SYSTEM INLET FRONT VR": [26.5]},
        "Exhaust": {"OCP OUTLET": [30.5], "SCM OUTLET": [31.0]},
        "SystemBoard": {"SYSTEM FIO": [35.5]},
        "VoltageRegulator": {
            "P0 REAR VR": [32.0],
            "P0 VDD 18 S5": [31.0],
            "P0 VDD 33 S5": [35.0],
            "P0 VDD CR CPU0": [35.0],
            "P0 VDD CR CPU1": [37.0],
            "P0 VDD IO": [33.0],
            "VR 3V3 AUX": [37.0],
            "VR 5V AUX": [37.0],
        },
    }


def test_kenya_fans():
    """The 12 fans are read from their sensors: the Fans of the ThermalSubsystem have no reading."""
    fans = kenya_metrics().Fans.Fan
    assert sorted(fans, key=lambda name: int(name.split()[-1])) == [f"SYSTEM FAN {n}" for n in range(12)]
    assert all(metric.get_values() and metric.get_values()[0] > 0 for metric in fans.values())


def test_kenya_power():
    """The BMC of a Kenya exposes no power of the server nor of its power supplies, only the one of the
    voltage regulators of its CPU."""
    metrics = kenya_metrics()
    power = {name: metric.get_values() for name, metric in metrics.PowerConsumption.BMC.items()}
    assert power == {"Server": [], "P0 VDD CR CPU0": [6.0], "P0 VDD CR CPU1": [6.0], "P0 VDD IO": [7.0]}
    assert not metrics.PowerSupplies.BMC


def test_kenya_monitored_sensors():
    """The TelemetryService report holds the 12 temperatures, the 12 fans and the 3 regulators powers."""
    bmc = OpenBMC(pathlib.Path(""), None)
    with patch.object(OpenBMC, "get_redfish_url", side_effect=lambda url, *_: KENYA_TREE.get(url)):
        sensors = bmc._monitored_sensors()
    # The Sensors collection of the Chassis chassis is empty
    assert {url: len(urls) for url, urls in sensors.items() if urls} == {"/redfish/v1/Chassis/HPM/Sensors": 27}
