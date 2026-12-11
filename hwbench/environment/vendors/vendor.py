from __future__ import annotations

import configparser
import json
import logging
import os
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from threading import Event

from hwbench.utils import helpers as h

from .bmc import BMC
from .cdu import CDU
from .cdus import init as init_cdu
from .monitoring_device import DeviceError, init_timeout, redact_secrets, retry_until_ready, section_value
from .pdu import PDU


class Vendor(ABC):
    def __init__(self, out_dir, dmi, monitoring_config_filename: str):
        self.out_dir = out_dir
        self.dmi = dmi
        self.bmc: BMC | None = None
        self.pdus: list[PDU] = []
        self.cdus: list[CDU] = []
        self.monitoring_config_filename = monitoring_config_filename
        # Empty without environment file: the settings of the monitoring take their default values
        self.monitoring_config_file = configparser.ConfigParser(allow_no_value=True, interpolation=None)
        # Why save_redfish_config() could not connect to the BMC, not to wait for it again
        self.redfish_config_error: DeviceError | None = None

    @abstractmethod
    def detect(self) -> bool:
        return False

    @abstractmethod
    def save_bios_config(self):
        pass

    @abstractmethod
    def save_bmc_config(self):
        pass

    @abstractmethod
    def name(self) -> str:
        pass

    def get_monitoring_config_filename(self):
        return self.monitoring_config_filename

    def _load_vendor(self, directory: str, vendor: str):
        """Load the vendors/<vendor_name>/check module."""
        from importlib import import_module
        from importlib.util import find_spec

        vendor_modulename = f"hwbench.environment.vendors.{directory}.{vendor}"
        if not find_spec(vendor_modulename):
            h.fatal(f"cannot_find vendor module {vendor_modulename}")

        return import_module(vendor_modulename)

    def prepare(self):
        """If the vendor needs some specific code to init itself."""
        if not self.bmc:
            self.bmc = BMC(self.out_dir, self)
            self.bmc.run()
        if not self.pdus:
            pdu_sections = self.find_monitoring_sections("PDU")
            for pdu_section in pdu_sections:
                pdu_driver_name = section_value(self.monitoring_config_file, "PDU", pdu_section, "driver")
                # for config backwards compatibility
                if pdu_driver_name.lower() == "raritan":
                    pdu_driver_name = "generic"
                pdu_driver = self._load_vendor("pdus", pdu_driver_name.lower()).init(self, pdu_section)
                self.pdus.append(pdu_driver)
        if not self.cdus:
            for section in self.find_monitoring_sections("CDU"):
                self.cdus.append(init_cdu(self, section))

    def get_bmc(self) -> BMC:
        """Return the BMC object"""
        if self.bmc:
            return self.bmc
        else:
            h.fatal("No bmc is configured")

    def save_redfish_config(self, filename: str, read: Callable[[BMC], dict]):
        """Save in filename of the out dir, as json, what read() returns from the BMC, its secrets redacted.

        It runs before the monitoring connects to the BMC: the session opened
        here is closed once saved, not to leave one behind on the BMC.
        """
        bmc = self.bmc
        # No BMC in the environment file, nothing to read from
        if not bmc or not bmc.bmc_section:
            return
        connected = bmc.logged
        if not connected:
            # A BMC not answering is not waited for again by the next configuration to save
            if self.redfish_config_error is None:
                # A BMC busy refuses connections for a few seconds: tried again like the monitoring does
                deadline = time.monotonic() + init_timeout(self.monitoring_config_file)
                try:
                    retry_until_ready("BMC", bmc.connect_redfish, bmc.get_retry_delays(), deadline, Event())
                except DeviceError as error:
                    self.redfish_config_error = error
            if self.redfish_config_error:
                # The monitoring tries again a BMC not ready, and stops hwbench on a BMC misconfigured
                logging.error(f"BMC: {self.redfish_config_error}, {filename} is not saved")
                return
        try:
            self.out_dir.joinpath(filename).write_text(json.dumps(redact_secrets(read(bmc)), indent=2))
        finally:
            if not connected:
                bmc.disconnect_redfish()

    def save_redfish_bios_config(self):
        """Save the BIOS configuration, read through Redfish, in bios-config.json."""
        self.save_redfish_config("bios-config.json", BMC.get_bios_config)

    def save_redfish_bmc_config(self):
        """Save the BMC configuration, read through Redfish, in bmc-config.json."""
        self.save_redfish_config("bmc-config.json", BMC.get_bmc_config)

    def disconnect(self):
        """Close the Redfish sessions of the BMC and of the PDUs, before hwbench exits.

        Left to the garbage collector, they are closed while Python exits, when the logout fails:
        "Cannot logout from redfish monitoring device", the session staying open on the device.
        """
        if self.bmc:
            self.bmc.disconnect_redfish()
        for pdu in self.pdus:
            pdu.disconnect_redfish()

    def get_pdus(self) -> list[PDU]:
        """Return a list of PDUs object"""
        return self.pdus

    def get_cdus(self) -> list[CDU]:
        """Return the cooling devices configured for this server."""
        return self.cdus

    def find_monitoring_sections(self, section_type: str, sections_list: list | None = None, max_sections=0):
        """Return sections of section_type from the environment file"""
        if sections_list is None:
            sections_list = []
        sections = []
        if not self.get_monitoring_config_filename():
            h.fatal("Missing environment file, please use the -e option.")

        if not os.path.isfile(self.get_monitoring_config_filename()):
            h.fatal(f"Environment file ({self.get_monitoring_config_filename()}) is not a file or does not exists.")
        # No interpolation: a password taking its value from another key would be left in the saved environment file
        self.monitoring_config_file = configparser.ConfigParser(allow_no_value=True, interpolation=None)
        self.monitoring_config_file.read(self.get_monitoring_config_filename())

        # If no sections list is provided, let's consider all of them
        if not len(sections_list):
            sections_list = self.monitoring_config_file.sections()

        for section in sections_list:
            if section in self.monitoring_config_file.sections():
                if self.monitoring_config_file.get(section, "type", fallback="") != section_type:
                    continue
                sections.append(section)
                if len(sections) == max_sections:
                    break

        return sections
