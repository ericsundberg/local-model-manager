#!/usr/bin/env python3
"""Install Local Model Manager for the current user, without elevated privileges."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home()
DATA_HOME = Path(os.environ.get('XDG_DATA_HOME', str(HOME / '.local/share'))).expanduser()
CONFIG_HOME = Path(os.environ.get('XDG_CONFIG_HOME', str(HOME / '.config'))).expanduser()
BIN_HOME = HOME / '.local/bin'
APP = DATA_HOME / 'local-model-manager'
CONFIG = CONFIG_HOME / 'local-model-manager'
DESKTOP = DATA_HOME / 'applications/org.localmodelmanager.app.desktop'
ICON = DATA_HOME / 'icons/hicolor/scalable/apps/org.localmodelmanager.app.svg'
LAUNCHER = BIN_HOME / 'local-model-manager'


def check():
    if sys.version_info < (3, 10):
        sys.exit('Python 3.10 or newer is required.')
    for cmd in ('docker',):
        if not shutil.which(cmd):
            print(f'Warning: {cmd} not found. Install it to manage Docker deployments.')
    try:
        import gi
        gi.require_version('Gtk', '4.0')
        from gi.repository import Gtk  # noqa: F401
    except (ImportError, ValueError) as exc:
        sys.exit(f'GTK4 / PyGObject unavailable to {sys.executable}: {exc}\nInstall GTK4 and python-gobject using your distribution package manager.')


def migrate_config():
    CONFIG.mkdir(parents=True, exist_ok=True)
    # Copy only on first use, and only registrations that refer to real deployments.
    for source in sorted((ROOT / 'config/profiles').glob('*.json')):
        try:
            payload = json.loads(source.read_text())
            compose = payload.get('compose_file')
            if not compose or not Path(compose).expanduser().is_file():
                continue
        except (ValueError, TypeError, OSError):
            continue
        dest = CONFIG / 'profiles' / source.name
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest)
            print('Imported profile:', source.name)
            override = ROOT / 'config/overrides' / (source.stem + '.compose.json')
            if override.is_file():
                target = CONFIG / 'overrides' / override.name
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(override, target)
    for name in ('models.json', 'settings.json'):
        src = ROOT / 'config' / name
        dst = CONFIG / name
        if src.is_file() and not dst.exists() and src.stat().st_size:
            shutil.copy2(src, dst)


def install():
    check()
    migrate_config()
    APP.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.local-model-manager-', dir=APP.parent))
    try:
        for name in ('main.py',):
            shutil.copy2(ROOT / name, staging / name)
        for name in ('app', 'ui'):
            shutil.copytree(ROOT / name, staging / name,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        # Reinstall code atomically at directory level; never touch XDG config.
        old = APP.with_name(APP.name + '.previous-install')
        if old.exists():
            shutil.rmtree(old)
        if APP.exists():
            APP.rename(old)
        try:
            staging.rename(APP)
        except Exception:
            if old.exists():
                old.rename(APP)
            raise
        if old.exists():
            shutil.rmtree(old)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    BIN_HOME.mkdir(parents=True, exist_ok=True)
    LAUNCHER.write_text('#!/bin/sh\nexec /usr/bin/env python3 "' + str(APP / 'main.py') + '" "$@"\n')
    LAUNCHER.chmod(0o755)
    DESKTOP.parent.mkdir(parents=True, exist_ok=True)
    DESKTOP.write_text((ROOT / 'data/org.localmodelmanager.app.desktop').read_text().replace('@EXEC@', str(LAUNCHER)))
    ICON.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / 'data/org.localmodelmanager.app.svg', ICON)
    if shutil.which('update-desktop-database'):
        subprocess.run(['update-desktop-database', str(DESKTOP.parent)], check=False)
    print(f'Installed: {APP}\nConfiguration: {CONFIG}\nDesktop launcher: {DESKTOP}\nCommand: {LAUNCHER}')
    if str(BIN_HOME) not in os.environ.get('PATH', '').split(os.pathsep):
        print(f'Add {BIN_HOME} to PATH to use local-model-manager in a terminal.')


if __name__ == '__main__':
    install()
