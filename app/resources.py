"""Conservative, advisory VRAM sizing for local GGUF deployments.

GGUF file size is a lower-bound proxy for weight storage, not a prediction
of peak Vulkan VRAM consumption (KV cache, compute buffers, and overhead vary).
"""
from dataclasses import dataclass
from pathlib import Path

MIB = 1024 * 1024
RESERVE_MIB = 1024


@dataclass(frozen=True)
class MemoryAssessment:
    model_mib: int
    available_mib: int | None
    reserve_mib: int
    warning: bool
    reason: str


def assess_model_memory(model_path: Path, available_bytes: int | None,
                        reserve_mib: int = RESERVE_MIB) -> MemoryAssessment:
    """Compare file size plus reserve against reported free VRAM.

    Does not block loading or imply that the model will fit when warning=False.
    """
    size = Path(model_path).stat().st_size
    model_mib = (size + MIB - 1) // MIB
    available_mib = None if available_bytes is None else max(0, available_bytes // MIB)
    if available_mib is None:
        return MemoryAssessment(model_mib, None, reserve_mib, True,
                                "GPU memory information is unavailable.")
    warning = model_mib + reserve_mib > available_mib
    reason = ("Estimated model weight size plus a 1 GiB reserve exceeds reported "
              "free VRAM." if warning else
              "File-size check passed; runtime buffers and KV cache may still exceed VRAM.")
    return MemoryAssessment(model_mib, available_mib, reserve_mib, warning, reason)
