
"""GPU discovery and memory monitoring for Linux AMD GPUs."""

from dataclasses import dataclass
from pathlib import Path


DRM_ROOT = Path("/sys/class/drm")
MIB = 1024 * 1024


@dataclass(frozen=True)
class GPUStats:
    device: str
    name: str
    total_bytes: int
    used_bytes: int

    @property
    def available_bytes(self) -> int:
        return max(0, self.total_bytes - self.used_bytes)

    @property
    def utilization(self) -> float:
        if self.total_bytes <= 0:
            return 0.0
        return self.used_bytes / self.total_bytes * 100

    @property
    def total_mib(self) -> float:
        return self.total_bytes / MIB

    @property
    def used_mib(self) -> float:
        return self.used_bytes / MIB

    @property
    def available_mib(self) -> float:
        return self.available_bytes / MIB


class GPUMonitor:
    """Read AMD GPU memory statistics from Linux DRM sysfs."""

    def __init__(self, drm_root: Path = DRM_ROOT):
        self.drm_root = Path(drm_root)

    def discover(self) -> list[Path]:
        devices = []

        for card in sorted(self.drm_root.glob("card[0-9]*")):
            if not card.name[4:].isdigit():
                continue

            device = card / "device"

            if not (
                (device / "mem_info_vram_total").is_file()
                and (device / "mem_info_vram_used").is_file()
            ):
                continue

            devices.append(card)

        return devices

    def _read_integer(self, path: Path) -> int:
        return int(path.read_text(encoding="utf-8").strip())

    def _device_name(self, card: Path) -> str:
        device = card / "device"

        try:
            vendor = (device / "vendor").read_text().strip()
            pci_device = (device / "device").read_text().strip()
        except OSError:
            return f"GPU ({card.name})"

        if vendor.lower() == "0x1002":
            return f"AMD GPU {pci_device} ({card.name})"

        return f"GPU {pci_device} ({card.name})"

    def get_stats(self) -> list[GPUStats]:
        results = []

        for card in self.discover():
            device = card / "device"

            try:
                total = self._read_integer(
                    device / "mem_info_vram_total"
                )
                used = self._read_integer(
                    device / "mem_info_vram_used"
                )

                if total <= 0 or used < 0:
                    continue

                results.append(
                    GPUStats(
                        device=card.name,
                        name=self._device_name(card),
                        total_bytes=total,
                        used_bytes=used,
                    )
                )
            except (OSError, ValueError):
                continue

        return results
