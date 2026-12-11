from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from hwbench.environment.vendors.bmc import BMC
from hwbench.environment.vendors.generic import GenericVendor
from hwbench.environment.vendors.mock import MockedBMC

LOCATION = "[Location]\nCountry=FR\n"
BMC_SECTION = "[default]\nusername=admin\npassword=secret\ntype=BMC\n"


@pytest.mark.parametrize(
    ("environment", "expected_bmc"),
    [
        (None, MockedBMC),
        (LOCATION, MockedBMC),
        (LOCATION + BMC_SECTION, BMC),
    ],
)
def test_bmc(tmp_path, environment, expected_bmc):
    environment_file = ""
    if environment is not None:
        environment_file = str(tmp_path.joinpath("environment.cfg"))
        tmp_path.joinpath("environment.cfg").write_text(environment)
    vendor = GenericVendor(tmp_path, None, environment_file)
    with patch.object(BMC, "run"):
        vendor.prepare()
    assert type(vendor.get_bmc()) is expected_bmc


@pytest.mark.parametrize("with_bmc", [True, False])
def test_disconnect(with_bmc):
    """The Redfish sessions of the BMC and of every PDU are closed before hwbench exits."""
    vendor = GenericVendor(None, None, "")
    vendor.bmc = MagicMock() if with_bmc else None
    vendor.pdus = [MagicMock(), MagicMock()]
    vendor.disconnect()
    if vendor.bmc:
        vendor.bmc.disconnect_redfish.assert_called_once_with()
    for pdu in vendor.pdus:
        pdu.disconnect_redfish.assert_called_once_with()
