from hwbench.environment.vendors.vendor import Vendor

from .ami_aptio import Ami_Aptio

# The AMD platforms whose BIOS configuration is read from their OpenBMC through Redfish,
# by their DMI product name lowercased: the others are read by the AMI Aptio tool
OPENBMC_PLATFORMS = {
    "kenya",
}


class Amd(Vendor):
    def detect(self) -> bool:
        return self.dmi.info("sys_vendor") == "AMD Corporation"

    def save_bios_config(self):
        product = self.dmi.info("product_name") or ""
        if product.lower() in OPENBMC_PLATFORMS:
            self.save_redfish_bios_config()
        else:
            Ami_Aptio(self.out_dir).run()

    def save_bmc_config(self):
        return

    def name(self) -> str:
        return "AMD Corporation"
