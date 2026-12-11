"""Intel vendor-specific implementation"""

from __future__ import annotations

import functools
import re

from hwbench.bench.monitoring_structs import Power, PowerCategories, PowerConsumptionContext
from hwbench.environment.vendors.openbmc import OpenBMC

# The sensors of the power of the system fans of Avenue City, one per fan board, like "System Fans SE 12V Output Power"
FANS_POWER_SENSOR = re.compile(r"System Fans .+ Output Power")


class IntelBMC(OpenBMC):
    """The OpenBMC of Intel Avenue City: its power is read from the Power resource of its baseboard"""

    @functools.cache
    def _check_avenue_city(self) -> bool:
        """Check if this is Avenue City platform (lazy detection), cached like the other detections"""
        try:
            chassis_list = self._get_chassis()
            for chassis_url in chassis_list:
                if "AVC_Baseboard" in chassis_url:
                    print("Detected Intel Avenue City platform")
                    return True
        except Exception as e:
            print(f"WARNING: Could not check for Avenue City platform: {e}")

        return False

    def detect(self):
        """Detect Intel BMC and platform type"""
        super().detect()
        # Trigger Avenue City detection
        self._check_avenue_city()

    def get_power(self):
        """Override to handle Avenue City's multiple chassis

        Avenue City has multiple chassis (AVC_Baseboard, AVC_2UDIMM_Baseboard).
        We want the main baseboard (AVC_Baseboard) for power metrics.
        """
        if not self._check_avenue_city():
            return super().get_power()

        # The Power urls of all chassis, only the one used being read
        powers = self._get_chassis_powers()

        # For Avenue City, prefer AVC_Baseboard which has the power data, fallback to first available
        url = powers.get("AVC_Baseboard") or next(iter(powers.values()), "")
        if not url:
            return {}
        # Empty when the BMC does not answer
        return self.get_redfish_url(url) or {}

    def read_oob_power_consumption(self, power_consumption: PowerConsumptionContext) -> PowerConsumptionContext:
        """Override to prevent duplicate power entries.

        Intel Avenue City provides detailed power breakdown which is handled
        in read_power_consumption() with cleaned names (Server, CPU, Memory).
        We skip the parent's read_oob_power_consumption() to avoid duplicates
        with raw names (System Power Control, Processors Power Control, etc.).
        The other Intel platforms, read by the generic driver, report them with their raw names.
        """
        if not self._check_avenue_city():
            return super().read_oob_power_consumption(power_consumption)
        # Don't call parent - read_power_consumption handles it with cleaned names
        return power_consumption

    def read_power_consumption(self, power_consumption: PowerConsumptionContext) -> PowerConsumptionContext:
        """Override to handle Intel Avenue City's power data structure

        Avenue City provides detailed power breakdown in PowerControl array:
        - System Power Control: Total server power
        - Processors Power Control: Total CPU power
        - Processor0 Power Control: Individual CPU power
        - Memories Power Control: Total memory power
        - Memory0 Power Control: Individual memory power
        """
        if not self._check_avenue_city():
            return super().read_power_consumption(power_consumption)

        power_data = self.get_power()
        if not power_data:
            return power_consumption

        power_controls = power_data.get("PowerControl", [])

        for pc in power_controls:
            name = pc.get("Name", "")
            power_watts = pc.get("PowerConsumedWatts")

            if power_watts is None:
                continue

            # System/Server total power
            if "System" in name or name == "Server":
                if str(PowerCategories.SERVER) not in power_consumption.BMC:
                    power_consumption.BMC[str(PowerCategories.SERVER)] = Power("Server")
                power_consumption.BMC[str(PowerCategories.SERVER)].add(power_watts)

            # CPU power (aggregate or individual)
            elif "Processor" in name:
                # Use aggregate "Processors" if available, otherwise individual
                # Check if this is the aggregate (plural) vs individual (Processor0, Processor1, etc.)
                if "Processors" in name:
                    # This is aggregate - check it's not also an individual like "Processor01"
                    # Extract what comes after "Processor" to see if it's just "s" or a number
                    after_processor = name.split("Processor")[1] if len(name.split("Processor")) > 1 else ""
                    if after_processor.startswith("s"):  # "Processors Power Control"
                        if "CPU" not in power_consumption.CPU:
                            power_consumption.CPU["CPU"] = Power("CPU")
                        power_consumption.CPU["CPU"].add(power_watts)
                else:
                    # Individual processor: Processor0, Processor1, Processor2, etc.
                    # Extract the processor name (e.g., "Processor0" from "Processor0 Power Control")
                    cpu_name = name.split()[0]
                    if cpu_name.startswith("Processor") and any(c.isdigit() for c in cpu_name):
                        if cpu_name not in power_consumption.CPU:
                            power_consumption.CPU[cpu_name] = Power(cpu_name)
                        power_consumption.CPU[cpu_name].add(power_watts)

            # Memory power (aggregate or individual)
            elif "Memor" in name:  # Matches both "Memory" and "Memories"
                # Use aggregate "Memories" if available, otherwise individual
                # Check if this is the aggregate (plural) vs individual (Memory0, Memory1, etc.)
                if "Memories" in name:
                    # This is aggregate - check it's not also an individual like "Memory01"
                    # Extract what comes after "Memor" to see if it's "ies" or a number
                    after_memor = name.split("Memor")[1] if len(name.split("Memor")) > 1 else ""
                    if after_memor.startswith("ies"):  # "Memories Power Control"
                        if "Memory" not in power_consumption.BMC:
                            power_consumption.BMC["Memory"] = Power("Memory")
                        power_consumption.BMC["Memory"].add(power_watts)
                else:
                    # Individual memory: Memory0, Memory1, Memory2, etc.
                    # Extract the memory name (e.g., "Memory0" from "Memory0 Power Control")
                    mem_name = name.split()[0]
                    if mem_name.startswith("Memory") and any(c.isdigit() for c in mem_name):
                        if mem_name not in power_consumption.BMC:
                            power_consumption.BMC[mem_name] = Power(mem_name)
                        power_consumption.BMC[mem_name].add(power_watts)

        return self.read_fans_power(power_consumption)

    def _monitored_sensors(self) -> dict[str, set[str]]:
        """Add the fan power sensors of Avenue City to the OpenBMC ones."""
        sensors = super()._monitored_sensors()
        if not self._check_avenue_city():
            return sensors
        for collection_url, urls in self._get_fans_power_sensors().items():
            sensors.setdefault(collection_url, set()).update(urls)
        return sensors

    @functools.cache
    def _get_fans_power_sensors(self) -> dict[str, set[str]]:
        """Auto-detect the Chassis Sensors of the power of the system fans.

        Returns their urls grouped by the collection holding them, like _get_gpu_sensors(),
        analyzed from the sensors read once by _get_sensors().
        """
        sensors: dict[str, set[str]] = {}
        for collection_url, collection in self._get_sensors().items():
            for url, sensor in collection.items():
                if (
                    sensor
                    and sensor.get("ReadingType") == "Power"
                    and FANS_POWER_SENSOR.fullmatch(sensor.get("Name", ""))
                ):
                    sensors.setdefault(collection_url, set()).add(url)
        return sensors

    def read_fans_power(self, power_consumption: PowerConsumptionContext) -> PowerConsumptionContext:
        """Add the power of the system fans, the sum of the ones of their fan boards, like HPE reports it."""
        readings = [
            sensor["Reading"]
            for collection_url, sensor_urls in self._get_fans_power_sensors().items()
            for _, sensor in self._member_bodies(collection_url, sensor_urls)
            if sensor.get("Reading") is not None
        ]
        if readings:
            name = str(PowerCategories.FANS)
            if name not in power_consumption.BMC:
                power_consumption.BMC[name] = Power(name)
            power_consumption.BMC[name].add(sum(readings))
        return power_consumption
