"""The BMC of the servers running OpenBMC"""

from __future__ import annotations

import functools
import re

from hwbench.bench.monitoring_structs import (
    FansContext,
    MonitorMetric,
    Power,
    PowerConsumptionContext,
    Temperature,
    ThermalContext,
)
from hwbench.environment.vendors.bmc import BMC

# The words naming a voltage regulator, by the rail it powers or as a VR, like in the "P0 VDD CR CPU0 TEMP C"
# and "P0 REAR VR TEMP" sensors of an AMD Kenya
VOLTAGE_REGULATOR_WORDS = {"VR", "VDD"}

# The sensors of the power of the voltage regulators of a CPU, like "P0 VDD CR CPU0 PWR W" on an AMD Kenya,
# whose BMC exposes no power of the server, nor of its power supplies: reported in the BMC context by the name
# of their rail, like "P0 VDD CR CPU0"
VOLTAGE_REGULATOR_POWER_SENSOR = re.compile(r"(P\d+ VDD .+) PWR W")


class OpenBMC(BMC):
    """The BMC of a server running OpenBMC, like Intel Avenue City and AMD Kenya.

    bmcweb, its Redfish server, exposes the temperatures and the fan speeds in the Sensors
    collection of each chassis, where the generic driver reads the Thermal resource.
    """

    @functools.cache
    def _get_chassis_thermals(self) -> dict[str, str]:
        """Return the url of the sensors of each chassis: its Sensors collection, its ThermalSubsystem
        sensors without one, or its Thermal resource without them.

        The Sensors collection comes first: bmcweb lists every sensor in it, while the ThermalMetrics
        of a ThermalSubsystem, like the one of an AMD Kenya, only holds their readings, without names.
        """
        thermals = {}
        for chassis_url in self._get_chassis():
            chassis = self.get_redfish_url(chassis_url)
            chassis_name = chassis_url.rstrip("/").split("/")[-1]

            # The Sensors collection of the chassis, like on Avenue City and Kenya
            sensors_url = self._chassis_item_url(chassis, "Sensors")
            if sensors_url:
                thermals[chassis_name] = sensors_url
                continue

            # Then the ThermalSubsystem
            thermal_subsystem = chassis.get("ThermalSubsystem")
            if thermal_subsystem and "@odata.id" in thermal_subsystem:
                thermal_subsystem_url = thermal_subsystem["@odata.id"]

                # Get the ThermalSubsystem object to check for Sensors collection
                thermal_subsystem_data = self.get_redfish_url(thermal_subsystem_url)

                # Look for temperature-related endpoints
                sensor_url = None

                # Check for Sensors collection in ThermalSubsystem
                if thermal_subsystem_data and "Sensors" in thermal_subsystem_data:
                    sensors_ref = thermal_subsystem_data["Sensors"]
                    if isinstance(sensors_ref, dict) and "@odata.id" in sensors_ref:
                        sensor_url = sensors_ref["@odata.id"]

                # Check for ThermalMetrics (common in Redfish 2020+)
                if not sensor_url and thermal_subsystem_data and "ThermalMetrics" in thermal_subsystem_data:
                    metrics_ref = thermal_subsystem_data["ThermalMetrics"]
                    if isinstance(metrics_ref, dict) and "@odata.id" in metrics_ref:
                        sensor_url = metrics_ref["@odata.id"]

                # Check for TemperatureSensors (some implementations)
                if not sensor_url and thermal_subsystem_data and "TemperatureSensors" in thermal_subsystem_data:
                    temp_ref = thermal_subsystem_data["TemperatureSensors"]
                    if isinstance(temp_ref, dict) and "@odata.id" in temp_ref:
                        sensor_url = temp_ref["@odata.id"]

                if sensor_url:
                    thermals[chassis_name] = sensor_url
                else:
                    # No specific sensors endpoint found in ThermalSubsystem
                    # Check if ThermalSubsystem itself has embedded sensor arrays (Sensors or Temperatures, not Fans)
                    if thermal_subsystem_data and any(k in thermal_subsystem_data for k in ["Sensors", "Temperatures"]):
                        thermals[chassis_name] = thermal_subsystem_url

            # Fallback to standard Thermal endpoint if nothing found yet
            if chassis_name not in thermals:
                thermal_url = self._chassis_item_url(chassis, "Thermal")
                if thermal_url:
                    thermals[chassis_name] = thermal_url

        return thermals

    def read_thermals(self, thermals: ThermalContext) -> ThermalContext:
        """Return the temperatures of the sensors of each chassis, classified by _temperature_context()."""
        chassis_thermals = self._get_chassis_thermals()
        temperature_sensors = self._get_temperature_sensors()

        # The chassis whose Sensors collection holds no temperature hwbench reports, like the empty
        # Chassis of a Kenya, do not count: its sensors would be named after the HPM for nothing
        reporting = [
            chassis
            for chassis in chassis_thermals
            if chassis not in temperature_sensors or temperature_sensors[chassis][1]
        ]
        for chassis, thermal_url in chassis_thermals.items():
            prefix = ""
            if len(reporting) > 1:
                prefix = chassis + "-"

            # A Sensors collection: only its temperature sensors hwbench reports are read
            if chassis in temperature_sensors:
                collection_url, sensor_urls = temperature_sensors[chassis]
                for _, sensor_data in self._member_bodies(collection_url, sensor_urls):
                    self._process_temperature_sensor(sensor_data, thermals, prefix)
                continue

            thermal_data = self.get_redfish_url(thermal_url)
            # A BMC not answering for this chassis, its sensors are read again at the next iteration
            if not thermal_data:
                continue

            # Check if this is ThermalSubsystem format (has Sensors array)
            if "Sensors" in thermal_data:
                sensors = thermal_data.get("Sensors", [])
                # ThermalSubsystem with Sensors
                for sensor in sensors:
                    # Process sensor directly (they're complete objects, not references)
                    self._process_temperature_sensor(sensor, thermals, prefix)

            # Also check for standard Temperatures array (fallback)
            elif "Temperatures" in thermal_data:
                temps = thermal_data.get("Temperatures", [])
                for t in temps:
                    if t.get("ReadingCelsius") is None or t["ReadingCelsius"] <= 0:
                        continue
                    name = prefix + t["Name"].split("Temp")[0].strip()

                    self.add_monitoring_value(
                        thermals,
                        t.get("PhysicalContext", "UnknownPhysicalContext"),
                        Temperature(name),
                        t["Name"],
                        t["ReadingCelsius"],
                    )
            # Unknown format - silently skip (don't spam console during monitoring loop)

        return thermals

    @functools.cache
    def _get_temperature_sensors(self) -> dict[str, tuple[str, set[str]]]:
        """Auto-detect the temperature sensors of the Sensors collections of the chassis.

        Returns, for each chassis exposing one, the url of its Sensors collection and the urls
        of the temperature sensors _temperature_context() classifies, analyzed from the sensors
        read once by _get_sensors(): reading back only those spares the requests of the others,
        like the individual DIMMs, on every monitoring iteration of a BMC without '$expand'. A
        sensor the BMC did not answer for is kept, to be classified when it answers.
        """
        sensors: dict[str, tuple[str, set[str]]] = {}
        for chassis, collection_url in self._get_chassis_thermals().items():
            collection = self._get_sensors().get(collection_url)
            if collection is None:
                continue
            sensors[chassis] = (
                collection_url,
                {
                    url
                    for url, sensor in collection.items()
                    # Filter to only temperature sensors by URL pattern
                    if "temperature_" in url.lower() and (sensor is None or self._temperature_context(sensor))
                },
            )
        return sensors

    def _process_temperature_sensor(self, sensor_data: dict, thermals: ThermalContext, prefix: str):
        """Add the reading of a temperature sensor, classified by _temperature_context()."""
        reading = sensor_data.get("Reading")
        name = sensor_data.get("Name", "Unknown")

        # Skip invalid readings
        if reading is None or reading <= 0:
            return

        physical_context = self._temperature_context(sensor_data)
        # If sensor doesn't match any enabled category, skip it
        if physical_context is None:
            return

        # Clean up sensor name - remove temperature-related suffixes only at the end, like the " TEMP C"
        # of "P0 VDD CR CPU0 TEMP C" on a Kenya, and the spaces bmcweb leaves for the parentheses
        # of "SYSTEM INLET (FRONT VR) TEMP"
        clean_name = name
        for suffix in [" Temperature", " Temp", " TEMP C", " TEMP"]:
            if clean_name.endswith(suffix):
                clean_name = clean_name[: -len(suffix)]
                break
        clean_name = prefix + " ".join(clean_name.split())

        self.add_monitoring_value(
            thermals,
            physical_context,
            Temperature(clean_name),
            name,
            reading,
        )

    @staticmethod
    def _temperature_context(sensor_data: dict) -> str | None:
        """Return the physical context of a temperature sensor, None for one hwbench skips.

        Categorizes sensors into:
        - Intake: Inlet temperature sensors
        - Exhaust: Outlet/exhaust temperature sensors
        - CPU: CPU die and DTS temperature sensors
        - Memory: DIMM/Memory temperature sensors
        - VoltageRegulator: the CPU voltage regulators, like "CPU1 VCCIN Temperature", or the ones
          named after their rail or as a VR without physical context, like the "P0 VDD CR CPU0 TEMP C"
          and "P0 REAR VR TEMP" of a Kenya
        - PowerSupply: the power supplies, like "PSU1 Temperature"
        - SystemBoard and Backplane: the other sensors the BMC reports in these physical contexts,
          like the board, BMC, front panel and drive backplane ones, and the front I/O board
          of the DC-MHS servers, like the "SYSTEM FIO TEMP" of a Kenya
        The individual DIMM sensors are skipped, the DIMM banks summing them up.

        The classification only depends on the name and the physical context of the sensor, not on
        its reading: it is done once, when detecting the sensors.
        """
        name = sensor_data.get("Name", "Unknown")
        reading_type = sensor_data.get("ReadingType", "")

        # Only process temperature readings
        if reading_type and reading_type != "Temperature":
            return None

        # Determine physical context from sensor name
        physical_context = "UnknownPhysicalContext"
        name_upper = name.upper()

        # === ENABLED SENSORS (uncomment to add more) ===

        # Intake/Inlet temperatures (air entering chassis)
        if "INLET" in name_upper or "INTAKE" in name_upper:
            physical_context = "Intake"

        # Exhaust temperatures (air leaving chassis), like the "Exit Air Temp" of the R4000 chassis
        elif "EXIT" in name_upper or "OUTLET" in name_upper or "EXHAUST" in name_upper:
            physical_context = "Exhaust"

        # CPU die and DTS (digital thermal sensor) temperatures (processor cores)
        elif ("CPU" in name_upper and "DIE" in name_upper) or "PROCESSOR" in name_upper or name_upper.startswith("DTS"):
            physical_context = "CPU"

        # Memory Bank temperatures (aggregate for left/right DIMM banks)
        # Matches: "Left DIMM Bank", "Right DIMM Bank", "temperature_Left_DIMM_Bank_Temp"
        # but NOT: "CPU0 DIMM", "DIMM A0", etc.
        elif "BANK" in name_upper and ("DIMM" in name_upper or "MEMORY" in name_upper or "MEM" in name_upper):
            physical_context = "Memory"

        # CPU voltage regulators, which the BMC reports in the CPU physical context, like the individual DIMMs,
        # or without physical context, named after their rail or as a VR
        elif (sensor_data.get("PhysicalContext") == "CPU" and "DIMM" not in name_upper) or (
            VOLTAGE_REGULATOR_WORDS & set(name_upper.split())
        ):
            physical_context = "VoltageRegulator"

        # Power supplies, which the BMC reports in the SystemBoard physical context
        elif "PSU" in name_upper:
            physical_context = "PowerSupply"

        # The board, BMC, front panel and drive backplane temperatures
        elif sensor_data.get("PhysicalContext") in ("SystemBoard", "Backplane"):
            physical_context = sensor_data["PhysicalContext"]

        # The front I/O board of the DC-MHS servers, reported without physical context
        elif "FIO" in name_upper.split():
            physical_context = "SystemBoard"

        # If sensor doesn't match any enabled category, skip it
        else:
            return None

        return physical_context

    @functools.cache
    def _get_fan_sensors(self) -> dict[str, tuple[str, set[str]]]:
        """Auto-detect the fan speed sensors of the Sensors collections of the chassis.

        Returns, for each chassis exposing one, the url of its Sensors collection and the urls
        of its rotational sensors, analyzed from the sensors read once by _get_sensors(), like
        _get_temperature_sensors(): the other sensors whose url names a fan, like their PWM,
        current or voltage, are not read back. A sensor the BMC did not answer for is kept.
        """
        sensors: dict[str, tuple[str, set[str]]] = {}
        for chassis, collection_url in self._get_chassis_thermals().items():
            collection = self._get_sensors().get(collection_url)
            if collection is None:
                continue
            sensors[chassis] = (
                collection_url,
                {
                    url
                    for url, sensor in collection.items()
                    # Filter to only fan sensors by URL pattern
                    if "fan" in url.lower() and (sensor is None or self._is_fan_speed(sensor))
                },
            )
        return sensors

    @staticmethod
    def _is_fan_speed(sensor_data: dict) -> bool:
        """Return whether a sensor is a fan/rotational one."""
        reading_type = sensor_data.get("ReadingType", "")
        return not reading_type or reading_type.lower() == "rotational"

    @staticmethod
    def _add_fan(fans: FansContext, fan: dict):
        name = fan.get("Name", "Unknown Fan")
        reading = fan.get("Reading")
        unit = fan.get("ReadingUnits", "RPM")

        if reading is not None and reading > 0:
            if name not in fans.Fan:
                fans.Fan[name] = MonitorMetric(name, unit)
            fans.Fan[name].add(reading)

    def read_fans(self, fans: FansContext) -> FansContext:
        """Return the fan speeds of the sensors of each chassis."""
        fan_sensors = self._get_fan_sensors()
        for chassis_name, sensor_url in self._get_chassis_thermals().items():
            # A Sensors collection: only its fan speed sensors are read
            if chassis_name in fan_sensors:
                collection_url, sensor_urls = fan_sensors[chassis_name]
                for _, sensor_data in self._member_bodies(collection_url, sensor_urls):
                    # A sensor not answering when detected is classified now
                    if self._is_fan_speed(sensor_data):
                        self._add_fan(fans, sensor_data)
                continue

            # Check for embedded Fans array (fallback), empty when the BMC does not answer
            sensor_collection = self.get_redfish_url(sensor_url) or {}
            for f in sensor_collection.get("Fans", []):
                self._add_fan(fans, f)

        return fans

    @functools.cache
    def _get_voltage_regulators_power_sensors(self) -> dict[str, set[str]]:
        """Auto-detect the Chassis Sensors of the power of the voltage regulators of the CPUs.

        Returns their urls grouped by the collection holding them, like _get_gpu_sensors(),
        analyzed from the sensors read once by _get_sensors().
        """
        sensors: dict[str, set[str]] = {}
        for collection_url, collection in self._get_sensors().items():
            for url, sensor in collection.items():
                if (
                    sensor
                    and sensor.get("ReadingType") == "Power"
                    and VOLTAGE_REGULATOR_POWER_SENSOR.fullmatch(sensor.get("Name", ""))
                ):
                    sensors.setdefault(collection_url, set()).add(url)
        return sensors

    def read_power_consumption(self, power_consumption: PowerConsumptionContext) -> PowerConsumptionContext:
        """Add the power of the voltage regulators of the CPUs, each one by the name of its rail."""
        super().read_power_consumption(power_consumption)
        for collection_url, sensor_urls in self._get_voltage_regulators_power_sensors().items():
            for _, sensor in self._member_bodies(collection_url, sensor_urls):
                match = VOLTAGE_REGULATOR_POWER_SENSOR.fullmatch(sensor.get("Name", ""))
                if not match or sensor.get("Reading") is None:
                    continue
                name = match.group(1)
                if name not in power_consumption.BMC:
                    power_consumption.BMC[name] = Power(name)
                power_consumption.BMC[name].add(sensor["Reading"])
        return power_consumption

    def _monitored_sensors(self) -> dict[str, set[str]]:
        """Add the temperature, fan speed and voltage regulator power sensors to the generic ones."""
        sensors = super()._monitored_sensors()
        for collection_url, urls in [
            *self._get_temperature_sensors().values(),
            *self._get_fan_sensors().values(),
            *self._get_voltage_regulators_power_sensors().items(),
        ]:
            sensors.setdefault(collection_url, set()).update(urls)
        return sensors
