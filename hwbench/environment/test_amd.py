from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from .test_vendors import saved_redfish_config
from .vendors.amd.amd import Amd
from .vendors.bmc import BMC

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
