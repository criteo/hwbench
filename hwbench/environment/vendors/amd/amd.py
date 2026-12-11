from hwbench.environment.vendors.openbmc import OpenBMC
from hwbench.environment.vendors.vendor import Vendor

from .ami_aptio import Ami_Aptio

# The AMD platforms running OpenBMC, by their DMI product name lowercased: their BMC is monitored
# by the OpenBMC driver, and their BIOS configuration read through Redfish, not by the AMI Aptio tool
OPENBMC_PLATFORMS = {
    "kenya",
}


class Amd(Vendor):
    def detect(self) -> bool:
        return self.dmi.info("sys_vendor") == "AMD Corporation"

    def runs_openbmc(self) -> bool:
        """Return whether this platform runs OpenBMC."""
        product = self.dmi.info("product_name") or ""
        return product.lower() in OPENBMC_PLATFORMS

    def prepare(self):
        """Use the OpenBMC driver on a platform running OpenBMC, the generic one on the others."""
        if self.runs_openbmc() and self.get_monitoring_config_filename():
            self.bmc = OpenBMC(self.out_dir, self)
            self.bmc.run()
        super().prepare()

    def save_bios_config(self):
        if self.runs_openbmc():
            self.save_redfish_bios_config()
        else:
            Ami_Aptio(self.out_dir).run()

    def save_bmc_config(self):
        return

    def name(self) -> str:
        return "AMD Corporation"
