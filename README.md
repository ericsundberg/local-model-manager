
# Local Model Manager

Local Model Manager is a lightweight, native Linux application for organizing and managing locally hosted large language models (LLMs).

Built with **Python and GTK4**, it provides a centralized interface for managing model files, controlling inference servers, and monitoring GPU memory without requiring Electron or a bundled web browser.

## Features

- **Model Management:** Register, organize, load, unload, and restart local language models.
- **Multiple Models:** Run multiple models simultaneously, with warnings about shared GPU resources.
- **GPU Monitoring:** View total, used, and available GPU memory, with automatic refreshes when models are loaded or unloaded.
- **Centralized Configuration:** Manage model paths, context lengths, server ports, and inference settings.
- **Runtime Integration:** Manage llama.cpp servers running natively or through Docker.
- **External Compatibility:** Use managed models with Open WebUI, Continue, and other OpenAI-compatible clients.
- **Lightweight Interface:** Native GTK4 interface with CSS styling and minimal resource overhead.

## Installation

### Requirements

- Linux with GTK4 support
- Python 3
- PyGObject
- GTK4
- llama.cpp for model inference
- Docker (optional, for containerized model servers)

### Arch Linux / CachyOS

Install the required dependencies:

```fish
sudo pacman -S --needed python python-gobject gtk4
```

Clone the repository:

```fish
git clone https://github.com/OWNER/local-model-manager.git
cd local-model-manager
```

Replace `OWNER` with the repository's GitHub account or organization.

### Running the Application

Once the application has been implemented, it will be launched with:

```fish
python main.py
```

**Development status:** The application is under development. Installation and launch instructions describe the intended setup and are not yet verified against a functional release.

## Configuration

Model configurations will be stored in JSON files. Users will be able to register models from existing directories without moving or duplicating their files.

The application will support configurable model directories and individual runtime settings.

## Technology

- **Python:** Application logic and system integration
- **GTK4 / PyGObject:** Native graphical interface
- **GtkBuilder XML:** Interface layouts
- **GTK CSS:** Interface styling
- **JSON:** Model registry and configuration
- **llama.cpp:** Initial inference backend

## License

Licensed under the **Apache License, Version 2.0**.

See [LICENSE](LICENSE) for the full license text.
