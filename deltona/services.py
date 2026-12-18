"""Service manager utilities."""

from __future__ import annotations

from contextlib import suppress
from importlib.metadata import entry_points
from pathlib import Path
from shlex import quote
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Literal, TypeAlias
import logging
import os
import plistlib
import shutil
import subprocess as sp
import sys

if TYPE_CHECKING:
    from collections.abc import Sequence

    from typing_extensions import Unpack

    from deltona.typing import ServiceOptions

__all__ = ('DEFAULT_DESCRIPTION', 'KEYRING_BACKEND', 'KEYRING_CREDENTIAL_NAME',
           'LAUNCHD_LABEL_PREFIX', 'SYSTEMD_HARDENING', 'ServiceKind', 'credential_path',
           'default_service_kind', 'disable_service', 'enable_service', 'encrypt_credential',
           'generate_service', 'generate_timer', 'install_service', 'launchd_label',
           'service_executable', 'service_path', 'timer_path', 'uninstall_service')

ServiceKind: TypeAlias = Literal['launchd', 'systemd-system', 'systemd-user']
"""
Kind of service manager a service definition targets.

:meta hide-value:
"""
KEYRING_BACKEND = 'systemd_creds_keyring.Keyring'
"""
Keyring backend a systemd service that loads :py:data:`KEYRING_CREDENTIAL_NAME` is pinned to.

:meta hide-value:
"""
KEYRING_CREDENTIAL_NAME = 'keyring'
"""
Name of the credential the ``systemd-creds-keyring`` keyring backend reads.

:meta hide-value:
"""
DEFAULT_DESCRIPTION = 'Managed by deltona.'
"""
Description given to a service when none is specified.

:meta hide-value:
"""
LAUNCHD_LABEL_PREFIX = 'sh.tat.deltona.'
"""
Reverse-DNS prefix given to launchd labels.

:meta hide-value:
"""
SYSTEMD_HARDENING = ('AmbientCapabilities=', 'CapabilityBoundingSet=', 'DevicePolicy=closed',
                     'LockPersonality=yes', 'MemoryDenyWriteExecute=yes', 'NoNewPrivileges=yes',
                     'PrivateDevices=yes', 'PrivateIPC=yes', 'PrivateTmp=yes', 'PrivateUsers=yes',
                     'ProcSubset=pid', 'ProtectClock=yes', 'ProtectControlGroups=yes',
                     'ProtectHome=read-only', 'ProtectHostname=yes', 'ProtectKernelLogs=yes',
                     'ProtectKernelModules=yes', 'ProtectKernelTunables=yes',
                     'ProtectProc=invisible', 'ProtectSystem=strict', 'RemoveIPC=yes',
                     'RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX', 'RestrictNamespaces=yes',
                     'RestrictRealtime=yes', 'RestrictSUIDSGID=yes',
                     'SystemCallArchitectures=native', 'SystemCallFilter=@system-service',
                     'SystemCallFilter=~@privileged @resources', 'UMask=0077')
"""
Sandboxing lines for a ``systemd-system`` service that only needs the network.

The home directory remains readable. ``uv tool install`` puts the commands there.

:meta hide-value:
"""
_SYSTEM_CREDSTORE_PATH = Path('/etc/credstore.encrypted')
_SYSTEMD_SYSTEM_PATH = Path('/etc/systemd/system')
log = logging.getLogger(__name__)


def default_service_kind() -> ServiceKind:
    """
    Get the service manager native to this platform.

    Returns
    -------
    ServiceKind
        ``launchd`` on macOS, otherwise ``systemd-user``.
    """
    return 'launchd' if sys.platform == 'darwin' else 'systemd-user'


def launchd_label(name: str) -> str:
    """
    Get the launchd label that corresponds to a service name.

    Parameters
    ----------
    name : str
        Service name.

    Returns
    -------
    str
        The name under :py:data:`LAUNCHD_LABEL_PREFIX`, unchanged if it is already there.
    """
    return name if name.startswith(LAUNCHD_LABEL_PREFIX) else f'{LAUNCHD_LABEL_PREFIX}{name}'


def service_executable(program: str) -> str:
    """
    Get the path a service definition should use to run a program.

    A copy inside the virtual environment running this command is only used when no other copy is
    on ``PATH``, because the service stops working when the environment is rebuilt or removed.

    Parameters
    ----------
    program : str
        Name of the program.

    Returns
    -------
    str
        The full path of the program, or ``program`` if it is not on ``PATH``.
    """
    if not (found := shutil.which(program)):
        return program
    if sys.prefix == sys.base_prefix or not Path(found).is_relative_to(sys.prefix):
        return found
    if outside := shutil.which(program,
                               path=os.pathsep.join(
                                   directory
                                   for directory in os.environ.get('PATH', '').split(os.pathsep)
                                   if not Path(directory).is_relative_to(sys.prefix))):
        return outside
    log.warning(
        'Using `%s` from a virtual environment. The service stops working if the environment is '
        'rebuilt or removed.', found)
    return found


def service_path(kind: ServiceKind, name: str) -> Path:
    """
    Get where a service definition of this kind belongs.

    Parameters
    ----------
    kind : ServiceKind
        Kind of service manager.
    name : str
        Service name.

    Returns
    -------
    Path
        Path to the service definition.
    """
    match kind:
        case 'launchd':
            return Path.home() / 'Library' / 'LaunchAgents' / f'{launchd_label(name)}.plist'
        case 'systemd-system':
            return _SYSTEMD_SYSTEM_PATH / f'{name}.service'
        case 'systemd-user':
            return Path.home() / '.config' / 'systemd' / 'user' / f'{name}.service'


def timer_path(kind: ServiceKind, name: str) -> Path | None:
    """
    Get where the systemd timer of a periodic service belongs.

    Parameters
    ----------
    kind : ServiceKind
        Kind of service manager.
    name : str
        Service name.

    Returns
    -------
    Path | None
        Path to the timer, or ``None`` for launchd. launchd schedules the job in the job
        definition.
    """
    return None if kind == 'launchd' else service_path(kind, name).with_suffix('.timer')


def credential_path(kind: ServiceKind, name: str) -> Path:
    """
    Get where an encrypted systemd credential belongs.

    Parameters
    ----------
    kind : ServiceKind
        Kind of service manager. ``systemd-user`` credentials go under the home directory.
    name : str
        File name of the credential.

    Returns
    -------
    Path
        Path to the encrypted credential.
    """
    return (_SYSTEM_CREDSTORE_PATH if kind == 'systemd-system' else Path.home() / '.config' /
            'credstore.encrypted') / name


def _systemd_quote(value: str) -> str:
    return '"{}"'.format(value.replace('\\', '\\\\').replace('"', '\\"'))


def generate_service(kind: ServiceKind, name: str, command: Sequence[str],
                     **options: Unpack[ServiceOptions]) -> str:
    """
    Generate a definition for a service.

    Parameters
    ----------
    kind : ServiceKind
        Kind of service manager.
    name : str
        Service name.
    command : Sequence[str]
        Command the service runs.
    **options : Unpack[ServiceOptions]
        How the service runs.

    Returns
    -------
    str
        The service definition. A periodic systemd service also needs the timer from
        :py:func:`generate_timer`.
    """
    environment = options.get('environment', {})
    interval = options.get('interval')
    if kind == 'launchd':
        return plistlib.dumps(
            {
                # launchd starts jobs with a minimal PATH, which would keep a daemon from finding
                # what it runs in a package manager's prefix.
                'EnvironmentVariables': {
                    'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                    **environment
                },
                'Label': launchd_label(name),
                'ProgramArguments': list(command),
                'RunAtLoad': True,
                **({
                    'StartInterval': round(interval)
                } if interval else {
                       'KeepAlive': True
                   })
            },
            sort_keys=True).decode()
    lines = ['[Unit]', f'Description={options.get("description", DEFAULT_DESCRIPTION)}']
    if kind == 'systemd-system':
        lines += ['Wants=network-online.target', 'After=network-online.target']
    lines += ['', '[Service]', f'Type={"oneshot" if interval else "simple"}']
    if kind == 'systemd-system' and (user := options.get('user')):
        lines.append(f'User={user}')
    lines.append(f'ExecStart={" ".join(quote(part) for part in command)}')
    if not interval:
        lines += ['Restart=on-failure', 'RestartSec=30']
    if KEYRING_CREDENTIAL_NAME in options.get('credentials', {}):
        # Without this, keyring picks among every installed backend and can fall back to another
        # one when the credential lacks an entry.
        environment = {'PYTHON_KEYRING_BACKEND': KEYRING_BACKEND, **environment}
    lines += [
        f'Environment={_systemd_quote(f"{key}={value}")}' for key, value in environment.items()
    ]
    lines += [
        f'LoadCredentialEncrypted={key}:{path}'
        for key, path in options.get('credentials', {}).items()
    ]
    if kind == 'systemd-system' and options.get('harden'):
        lines += SYSTEMD_HARDENING
        lines += [
            f'ReadWritePaths={_systemd_quote(str(path))}'
            for path in options.get('read_write_paths', ())
        ]
    lines += options.get('extra_service_lines', ())
    if not interval:
        target = 'multi-user.target' if kind == 'systemd-system' else 'default.target'
        lines += ['', '[Install]', f'WantedBy={target}']
    return '\n'.join((*lines, ''))


def generate_timer(name: str, interval: float, *, description: str = DEFAULT_DESCRIPTION) -> str:
    """
    Generate the systemd timer that starts a periodic service.

    The first run happens one minute after boot, or immediately when the timer starts later than
    that. Each later run happens ``interval`` seconds after the previous one started.

    Parameters
    ----------
    name : str
        Service name.
    interval : float
        Seconds between runs.
    description : str
        Human-readable description.

    Returns
    -------
    str
        The timer definition.
    """
    return '\n'.join(('[Unit]', f'Description={description}', '', '[Timer]', 'OnBootSec=1min',
                      f'OnUnitActiveSec={round(interval)}s', f'Unit={name}.service', '',
                      '[Install]', 'WantedBy=timers.target', ''))


def encrypt_credential(kind: ServiceKind, file_name: str, data: bytes, *, name: str) -> Path:
    """
    Encrypt data into a credential a systemd service can load.

    A ``systemd-system`` credential needs root privileges. A ``systemd-user`` credential is scoped
    to the account writing it. Scoping to an account requires systemd 256. A credential named
    :py:data:`KEYRING_CREDENTIAL_NAME` is read through the ``systemd-creds-keyring`` keyring
    backend. A warning is logged when ``systemd-creds-keyring`` is not installed in the current
    environment.

    Parameters
    ----------
    kind : ServiceKind
        Kind of service manager.
    file_name : str
        File name of the credential.
    data : bytes
        Plaintext to encrypt.
    name : str
        Credential name the service loads the data under.

    Returns
    -------
    Path
        Path the credential was written to.

    Raises
    ------
    subprocess.CalledProcessError
        If ``systemd-creds`` fails.
    """  # ruff: ignore[extraneous-docstring-exception]
    if name == KEYRING_CREDENTIAL_NAME and not entry_points(group='keyring.backends',
                                                            name='systemd-creds'):
        log.warning(
            'systemd-creds-keyring is not installed. The service cannot read its secrets without'
            ' systemd-creds-keyring. Install systemd-creds-keyring beside deltona, for example'
            ' with'
            ' `uv tool install deltona --with systemd-creds-keyring`.')
    path = credential_path(kind, file_name)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    encrypted = sp.run(('systemd-creds', *(('--user',) if kind == 'systemd-user' else
                                           ()), 'encrypt', f'--name={name}', '-', '-'),
                       capture_output=True,
                       check=True,
                       input=data).stdout
    # The new credential is written beside the old one and moved over it. A failed write does not
    # modify the old credential.
    with NamedTemporaryFile(delete=False, dir=path.parent, prefix=f'.{path.name}.') as f:
        f.write(encrypted)
    Path(f.name).replace(path)
    log.info('Wrote `%s`.', path)
    return path


def _systemctl(kind: ServiceKind, *args: str) -> tuple[str, ...]:
    return ('systemctl', *(('--user',) if kind == 'systemd-user' else ()), *args)


def enable_service(kind: ServiceKind, name: str) -> None:
    """
    Enable an installed service and start it, replacing it if it is already running.

    A rewritten definition does not reach the process running the old one, so the service is
    restarted rather than started. A periodic systemd service is enabled through its timer.

    Parameters
    ----------
    kind : ServiceKind
        Kind of service manager.
    name : str
        Service name.
    """
    if kind == 'launchd':
        # launchctl will not bootstrap a label that is already loaded. Booting out a label that was
        # never loaded exits non-zero. An unloaded label is the wanted state, not a failure.
        with suppress(sp.CalledProcessError):
            sp.run(('launchctl', 'bootout', f'gui/{os.getuid()}/{launchd_label(name)}'), check=True)
        sp.run(('launchctl', 'bootstrap', f'gui/{os.getuid()}', str(service_path(kind, name))),
               check=True)
        return
    timer = timer_path(kind, name)
    unit = timer.name if timer and timer.exists() else name
    sp.run(_systemctl(kind, 'daemon-reload'), check=True)
    sp.run(_systemctl(kind, 'enable', unit), check=True)
    sp.run(_systemctl(kind, 'restart', unit), check=True)


def install_service(kind: ServiceKind,
                    name: str,
                    command: Sequence[str],
                    *,
                    enable: bool = True,
                    **options: Unpack[ServiceOptions]) -> Path:
    """
    Write a service definition, plus a timer if periodic, and optionally enable the service.

    Parameters
    ----------
    kind : ServiceKind
        Kind of service manager.
    name : str
        Service name.
    command : Sequence[str]
        Command the service runs.
    enable : bool
        Enable and start the service once it is written, restarting it if it is already running.
    **options : Unpack[ServiceOptions]
        How the service runs.

    Returns
    -------
    Path
        Path the service definition was written to.
    """
    if kind == 'systemd-system' and options.get('harden'):
        # systemd refuses to start a unit whose ReadWritePaths= target is missing, and the sandbox
        # cannot create one.
        for write_path in options.get('read_write_paths', ()):
            if not write_path.exists():
                write_path.mkdir(parents=True)
                if user := options.get('user'):
                    shutil.chown(write_path, user, user)
    path = service_path(kind, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(generate_service(kind, name, command, **options), encoding='utf-8')
    log.info('Wrote `%s`.', path)
    if (timer := timer_path(kind, name)) is not None:
        if interval := options.get('interval'):
            timer.write_text(generate_timer(name,
                                            interval,
                                            description=options.get('description',
                                                                    DEFAULT_DESCRIPTION)),
                             encoding='utf-8')
            log.info('Wrote `%s`.', timer)
        elif timer.exists():
            # A loaded timer keeps starting the service after its file is deleted.
            with suppress(sp.CalledProcessError):
                sp.run(_systemctl(kind, 'disable', '--now', timer.name), check=True)
            timer.unlink()
    if enable:
        enable_service(kind, name)
    return path


def disable_service(kind: ServiceKind, name: str) -> None:
    """
    Stop a service and its timer, if one exists, and prevent the service from starting again.

    Succeeds whether or not the service is loaded.

    Parameters
    ----------
    kind : ServiceKind
        Kind of service manager.
    name : str
        Service name.
    """
    commands: tuple[tuple[str, ...], ...]
    match kind:
        case 'launchd':
            commands = (('launchctl', 'bootout', f'gui/{os.getuid()}/{launchd_label(name)}'),)
        case 'systemd-system' | 'systemd-user':
            commands = tuple(
                _systemctl(kind, 'disable', '--now', unit) for unit in (f'{name}.timer', name))
    for command in commands:
        # A unit that was never loaded makes the manager exit non-zero. An unloaded unit is the
        # wanted state, not a failure.
        with suppress(sp.CalledProcessError):
            sp.run(command, check=True)


def uninstall_service(kind: ServiceKind, name: str) -> Path | None:
    """
    Stop a service and delete its definition and timer.

    Parameters
    ----------
    kind : ServiceKind
        Kind of service manager.
    name : str
        Service name.

    Returns
    -------
    Path | None
        Path the definition was deleted from, or ``None`` if there was nothing there.
    """
    path = service_path(kind, name)
    # Disabling before deleting lets systemd remove the symlinks it made, which needs the unit.
    disable_service(kind, name)
    if not path.exists():
        log.info('No service definition at `%s`.', path)
        return None
    path.unlink()
    log.info('Removed `%s`.', path)
    if (timer := timer_path(kind, name)) is not None:
        timer.unlink(missing_ok=True)
        sp.run(_systemctl(kind, 'daemon-reload'), check=True)
    return path
