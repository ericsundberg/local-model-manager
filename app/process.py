"""Subprocess execution helper; no shell invocation."""
import subprocess


class CommandError(RuntimeError):
    pass


def run_command(args: list[str], timeout: float = 30) -> str:
    try:
        result = subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CommandError(f"Command failed: {exc}") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise CommandError(f"Command exited {result.returncode}: {detail}")
    return result.stdout.strip()
