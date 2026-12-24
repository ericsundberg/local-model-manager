#!/usr/bin/env python3
"""Remove installed desktop components, preserving models and user configuration."""
import os
from pathlib import Path
import shutil
import subprocess

HOME = Path.home()
DATA_HOME = Path(os.environ.get('XDG_DATA_HOME', str(HOME / '.local/share'))).expanduser()
APP = DATA_HOME / 'local-model-manager'
DESKTOP = DATA_HOME / 'applications/org.localmodelmanager.app.desktop'
ICON = DATA_HOME / 'icons/hicolor/scalable/apps/org.localmodelmanager.app.svg'
LAUNCHER = HOME / '.local/bin/local-model-manager'

for path in (DESKTOP, ICON, LAUNCHER):
    if path.is_file() or path.is_symlink():
        path.unlink()
        print('Removed', path)
if APP.is_dir():
    shutil.rmtree(APP)
    print('Removed', APP)
if shutil.which('update-desktop-database'):
    subprocess.run(['update-desktop-database', str(DESKTOP.parent)], check=False)
print('User configuration, GGUF models, and Docker deployments were preserved.')
