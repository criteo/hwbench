from __future__ import annotations

import importlib
from unittest.mock import patch

import pyudev

from hwbench.environment import block_devices


def test_import_without_libudev():
    """hwgraph imports this module on hosts without libudev: only listing the disks needs it."""
    with patch.object(pyudev, "Context", side_effect=ImportError("No library named udev")):
        importlib.reload(block_devices)
