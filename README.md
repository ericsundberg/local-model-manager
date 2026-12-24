# Local Model Manager

A lightweight GTK4 desktop application for managing locally hosted LLMs running through llama.cpp and Docker Compose.

Local Model Manager provides model start/stop controls, runtime status, GPU memory monitoring, and inference configuration.

## Requirements

- Linux desktop with GTK4 and PyGObject
- Python 3
- Docker with Compose support
- Existing llama.cpp model deployments

## Installation

Clone the repository and run the installer:

```sh
git clone https://github.com/ericsundberg/local-model-manager.git
cd local-model-manager
./install.sh
```

The installer does not require root privileges. It installs the application to `~/.local/share/local-model-manager`, creates a desktop launcher, and stores configuration in `~/.config/local-model-manager`.

Launch **Local Model Manager** from your desktop application menu or run:

```sh
~/.local/bin/local-model-manager
```

To update the application, pull the latest changes and rerun `./install.sh`.

## Uninstallation

From the cloned repository, run:

```sh
./uninstall.sh
```

This removes the installed application, desktop entry, icon, and launcher.

**Uninstallation preserves** model profiles, application configuration, GGUF files, and Docker deployments. User configuration remains in `~/.config/local-model-manager`.

## Development

Run directly from the repository:

```sh
python3 main.py
```

Run the tests:

```sh
python3 -m unittest discover -s tests -v
```