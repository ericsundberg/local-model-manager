
"""Provision and remove llama.cpp Vulkan Compose deployments."""
import json
import os
import re
import shutil
import socket
import tempfile
from dataclasses import asdict
from pathlib import Path

from app.config import ProfileStore
from app.models import ModelProfile
from app.paths import user_config_dir
from app.process import run_command
from app.registry import ModelRegistry

IMAGE = 'ghcr.io/ggml-org/llama.cpp:server-vulkan-v1.2.0'


def model_slug(name):
    slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')
    if not slug or len(slug) > 64:
        raise ValueError('Model name must produce a slug of 1–64 characters')
    return slug


def available_port(profiles, registry, *, exclude_registry_id=None, start=8001):
    used = {p.port for p in profiles}
    used.update(
        m['port'] for m in registry
        if m.get('id') != exclude_registry_id
        and type(m.get('port')) is int
    )
    for port in range(start, 65536):
        if port in used:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(('127.0.0.1', port))
            except OSError:
                continue
        return port
    raise RuntimeError('No available TCP ports')


def _gpu_group():
    renders = sorted(Path('/dev/dri').glob('renderD*'))
    if not renders:
        raise RuntimeError('No /dev/dri/renderD* GPU device found')
    return renders[0].stat().st_gid


def _write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


class DeploymentProvisioner:
    def __init__(self, profiles=None, registry=None, directory=None, runner=run_command):
        self.profiles = profiles if profiles is not None else ProfileStore()
        self.registry = registry if registry is not None else ModelRegistry()
        self.directory = (
            Path(directory) if directory is not None
            else user_config_dir() / 'deployments'
        )
        self.runner = runner

    def create(self, model_path, *, name=None, port=None, context_length=131072,
               gpu_layers=99, parallel=1, flash_attention='auto', alias=None,
               registry_id=None, network=None, render_gid=None):
        """Create a validated profile; leave existing files untouched on failure.

        Registry entries are retained until the caller explicitly removes them.
        """
        from app.inference_settings import InferenceSettings

        model = Path(model_path).expanduser().resolve()
        if not model.is_file() or model.suffix.lower() != '.gguf':
            raise ValueError('Select an existing GGUF file')

        name = name or model.stem
        slug = model_slug(name)
        existing = self.profiles.all()

        if any(p.id == slug or p.container_name == 'llama-' + slug for p in existing):
            raise ValueError('A deployment with this name already exists')
        if any(p.model_path.resolve() == model for p in existing):
            raise ValueError('This GGUF already has a managed deployment')

        entries = self.registry.all()
        if registry_id is not None and not any(
            m.get('id') == registry_id
            and Path(m.get('path', '')).resolve() == model
            for m in entries
        ):
            raise ValueError('Registry entry does not match selected GGUF')

        chosen = available_port(
            existing, entries, exclude_registry_id=registry_id
        )
        if port is None:
            port = chosen

        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('Invalid port')

        if port != chosen:
            occupied = {p.port for p in existing}
            occupied.update(
                m['port'] for m in entries
                if m.get('id') != registry_id
                and type(m.get('port')) is int
            )
            if port in occupied:
                raise ValueError('Port already assigned to another model')

            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                try:
                    sock.bind(('127.0.0.1', port))
                except OSError as exc:
                    raise ValueError('Port is in use') from exc

        alias = alias or f'models/{slug}.gguf'
        InferenceSettings(
            context_length, gpu_layers, parallel, flash_attention, alias
        ).validate()

        if network and (
            not isinstance(network, str)
            or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]*', network)
        ):
            raise ValueError('Invalid Docker network')

        gid = render_gid if render_gid is not None else _gpu_group()
        if type(gid) is not int or gid < 0:
            raise ValueError('Invalid GPU render group')

        target = self.directory / slug
        if target.exists():
            raise FileExistsError(f'Deployment directory exists: {target}')

        profile_file = self.profiles.directory / f'{slug}.json'
        if profile_file.exists():
            raise FileExistsError(f'Profile exists: {profile_file}')

        command = [
            '--model', '/models/model.gguf',
            '--host', '0.0.0.0',
            '--port', '8080',
            '--ctx-size', str(context_length),
            '--n-gpu-layers', str(gpu_layers),
            '--parallel', str(parallel),
            '--flash-attn', flash_attention,
            '--alias', alias,
        ]

        service = {
            'image': IMAGE,
            'container_name': 'llama-' + slug,
            'restart': 'no',
            'devices': ['/dev/dri:/dev/dri'],
            'group_add': [str(gid)],
            'volumes': [{
                'type': 'bind',
                'source': str(model),
                'target': '/models/model.gguf',
                'read_only': True,
            }],
            'ports': [f'127.0.0.1:{port}:8080'],
            'command': command,
        }

        document = {
            'name': 'lmm-' + slug,
            'services': {'llama': service},
        }

        if network:
            service['networks'] = ['default', network]
            document['networks'] = {
                network: {'external': True}
            }

        self.directory.mkdir(parents=True, exist_ok=True)
        temp = Path(tempfile.mkdtemp(
            prefix=f'.{slug}-', dir=self.directory
        ))
        created_target = False
        created_profile = False

        try:
            compose = temp / 'compose.json'
            env = temp / '.env'

            _write_json(compose, document)
            env.write_text(
                '# Managed by Local Model Manager\n',
                encoding='utf-8',
            )

            self.runner([
                'docker', 'compose',
                '-f', str(compose),
                '--env-file', str(env),
                'config', '--format', 'json',
            ], timeout=30)

            temp.rename(target)
            created_target = True

            profile = ModelProfile(
                id=slug,
                name=name,
                model_path=model,
                compose_file=target / 'compose.json',
                env_file=target / '.env',
                container_name='llama-' + slug,
                port=port,
                alias=alias,
                context_length=context_length,
                gpu_layers=gpu_layers,
            )

            self.profiles.directory.mkdir(parents=True, exist_ok=True)

            with profile_file.open('x', encoding='utf-8') as out:
                json.dump({
                    **asdict(profile),
                    'model_path': str(model),
                    'compose_file': str(profile.compose_file),
                    'env_file': str(profile.env_file),
                }, out, indent=2)
                out.write('\n')

            created_profile = True
            return profile

        except Exception:
            if temp.exists():
                shutil.rmtree(temp)
            if not created_profile and profile_file.exists():
                profile_file.unlink()
            if created_target:
                shutil.rmtree(target)
            raise

    def remove(self, profile_id):
        """Remove a managed deployment without deleting its model or registry entry.

        Docker teardown must succeed before any manager-owned files are deleted.
        """
        from app.inference_settings import override_path

        profile = self.profiles.get(profile_id)

        # Only IDs generated by model_slug() are accepted as deployment names.
        if (
            not isinstance(profile_id, str)
            or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', profile_id)
            or len(profile_id) > 64
        ):
            raise ValueError('Invalid deployment ID')

        deployment_root = self.directory.resolve()
        profiles_root = self.profiles.directory.resolve()
        deployment_dir = (self.directory / profile_id).resolve()
        profile_file = (
            self.profiles.directory / f'{profile_id}.json'
        ).resolve()

        # Refuse paths that escape the application's managed directories.
        if deployment_dir.parent != deployment_root:
            raise ValueError('Deployment directory is outside the managed directory')

        if profile_file.parent != profiles_root:
            raise ValueError('Profile file is outside the managed profile directory')

        expected_compose = deployment_dir / 'compose.json'
        expected_env = deployment_dir / '.env'

        if profile.compose_file.resolve() != expected_compose:
            raise ValueError('Profile Compose file is not manager-owned')

        if profile.env_file.resolve() != expected_env:
            raise ValueError('Profile environment file is not manager-owned')

        if not expected_compose.is_file():
            raise FileNotFoundError(
                f'Managed Compose file not found: {expected_compose}'
            )

        if not expected_env.is_file():
            raise FileNotFoundError(
                f'Managed environment file not found: {expected_env}'
            )

        if not profile_file.is_file():
            raise FileNotFoundError(
                f'Managed profile file not found: {profile_file}'
            )

        override = override_path(profile)
        override_root = override.parent.resolve()

        if override.resolve().parent != override_root:
            raise ValueError('Inference override is outside its managed directory')

        # Compose down removes the deployment container and its non-external
        # network. Deliberately omit --volumes and --rmi.
        args = [
            'docker', 'compose',
            '-f', str(expected_compose),
        ]

        if override.is_file():
            args.extend(['-f', str(override)])

        args.extend([
            '--env-file', str(expected_env),
            'down',
        ])

        # If Docker teardown fails, preserve all files and the profile listing.
        self.runner(args, timeout=90)

        # Remove only the override belonging to this profile.
        if override.is_file():
            override.unlink()

        # Remove the deployment directory created by create().
        shutil.rmtree(deployment_dir)

        # Remove the profile registration last.
        profile_file.unlink()

        return True
