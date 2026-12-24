"""XDG paths for mutable Local Model Manager state."""
import os
from pathlib import Path


def user_config_dir() -> Path:
    base = os.environ.get('XDG_CONFIG_HOME')
    return (Path(base).expanduser() if base and Path(base).is_absolute() else Path.home() / '.config') / 'local-model-manager'
