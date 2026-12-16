"""System utilities."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from shlex import quote
from time import sleep
from typing import TYPE_CHECKING, Any, NamedTuple, cast
import configparser
import json
import logging
import os
import plistlib
import re
import subprocess as sp
import sys

from binaryornot.helpers import is_binary_string

from .io import context_os_open
from .string import slugify
from .typing import CDStatus, StrPath, StrPathMustExist

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

__all__ = (
    'CHROME_DEFAULT_CONFIG_PATH',
    'CHROME_DEFAULT_LOCAL_STATE_PATH',
    'IS_LINUX',
    'DeadLUKSEntry',
    'Disk',
    'MultipleKeySlots',
    'dead_luks_entries',
    'find_bluetooth_device_info_by_name',
    'get_disks',
    'get_kwriteconfig_commands',
    'inhibit_notifications',
    'kill_gamescope',
    'kill_wine',
    'live_luks_uuids',
    'pan_connect',
    'pan_disconnect',
    'patch_macos_bundle_info_plist',
    'reset_tpm_enrollment',
    'slug_rename',
    'uninhibit_notifications',
    'wait_for_disc',
)

CDROM_DRIVE_STATUS = 0x5326
IS_LINUX = sys.platform == 'linux'
"""
If the system is Linux.

:meta hide-value:
"""
IS_WINDOWS = sys.platform == 'win32' or sys.platform == 'cygwin'
CHROME_DEFAULT_CONFIG_PATH = Path('~/.config/google-chrome').expanduser()
"""
Default Chrome config path.

:meta hide-value:
"""
CHROME_DEFAULT_LOCAL_STATE_PATH = str(CHROME_DEFAULT_CONFIG_PATH / 'Local State')
"""
Default Chrome local state path.

:meta hide-value:
"""
log = logging.getLogger(__name__)


def wait_for_disc(drive_path: StrPathMustExist = 'dev/sr0', *, sleep_time: float = 1.0) -> bool:
    """
    Wait for a disc to be ready in a drive.

    For Linux only.

    Parameters
    ----------
    drive_path : StrPathMustExist
        Path to the optical drive device.
    sleep_time : float
        Seconds to sleep between polling attempts.

    Returns
    -------
    bool
        ``True`` if the disc is ready, ``False`` if interrupted.
    """
    import fcntl  # ruff:ignore[import-outside-top-level]

    with context_os_open(drive_path, os.O_RDONLY | os.O_NONBLOCK) as f:
        s = -1
        try:
            while (s := fcntl.ioctl(f, CDROM_DRIVE_STATUS)) != CDStatus.DISC_OK:
                sleep(sleep_time)
        except KeyboardInterrupt:
            pass
    return s == CDStatus.DISC_OK


_key: int | None = None


def inhibit_notifications(name: str = __name__, reason: str = 'No reason specified.') -> bool:
    """
    Disable notifications.

    This function is meant to be called from a separate thread from the working task thread during
    initialisation.

    Parameters
    ----------
    name : str
        Name of application.
    reason : str
        Reason for inhibition.

    Returns
    -------
    bool
        ``True`` if inhibited, ``False`` otherwise.
    """
    global _key  # ruff:ignore[global-statement]
    try:
        from pydbus import SessionBus  # ruff:ignore[import-outside-top-level]
    except (ImportError, ModuleNotFoundError):  # pragma: no cover
        log.exception('Cannot import pydbus.', stack_info=False)
        return False
    notifications = SessionBus().get('org.freedesktop.Notifications',
                                     '/org/freedesktop/Notifications')
    if notifications.Inhibited:
        return False
    log.debug('Disabling notifications.')
    _key = cast('Callable[..., int]', notifications.Inhibit)(name, reason, {})
    return True


def uninhibit_notifications() -> None:
    """
    Enable notifications.

    This function is meant to be called from a separate thread from the working task thread during
    clean-up.

    This function is not required to be called if the application will exit as the state will be
    restored on clean-up of the D-Bus connection.

    Raises
    ------
    ConnectionError
        If D-Bus connection is not available (which can be caused by not having pydbus installed).
    """
    global _key  # ruff:ignore[global-statement]
    try:
        from pydbus import SessionBus  # ruff:ignore[import-outside-top-level]
    except (ImportError, ModuleNotFoundError):  # pragma: no cover
        log.exception('Cannot import pydbus.', stack_info=False)
        return
    notifications = SessionBus().get('org.freedesktop.Notifications',
                                     '/org/freedesktop/Notifications')
    if not notifications:
        raise ConnectionError
    if not notifications.Inhibited:
        return
    if _key is not None:
        cast('Callable[[int], None]', notifications.UnInhibit)(_key)
        _key = None


def get_inhibitor(what: str, who: str, why: str, mode: str) -> int:
    try:
        from pydbus import SystemBus  # ruff:ignore[import-outside-top-level]
    except (ImportError, ModuleNotFoundError):  # pragma: no cover
        log.exception('Cannot import pydbus.', stack_info=False)
        return -1
    login1 = SystemBus().get('org.freedesktop.login1', '/org/freedesktop/login1')
    return cast('Callable[..., int]', login1['org.freedesktop.login1.Manager'].Inhibit)(what, who,
                                                                                        why, mode)


def find_bluetooth_device_info_by_name(name: str) -> tuple[str, dict[str, Any]]:
    """
    Get Bluetooth device information from D-Bus (bluez) by name.

    Note that not all devices present a name.

    Parameters
    ----------
    name : str
        Name of the device. Case sensitive.

    Returns
    -------
    tuple[str, dict[str, Any]]
        Returns the D-Bus object path and a dictionary representing the ``org.bluez.Device1``
        properties.

    Raises
    ------
    NotImplementedError
        If not on Linux.
    KeyError
        If no device is found.
    """
    if not IS_LINUX:
        raise NotImplementedError
    from pydbus import SystemBus  # ruff:ignore[import-outside-top-level]

    bluez = SystemBus().get('org.bluez', '/')
    for k, v in bluez['org.freedesktop.DBus.ObjectManager'].GetManagedObjects().items():
        if ('org.bluez.Device1' in v and 'Name' in v['org.bluez.Device1']
                and v['org.bluez.Device1']['Name'] == name):
            return k, dict(v['org.bluez.Device1'])
    raise KeyError(name)


def pan_connect(device_mac: str, hci: str = 'hci0') -> None:
    """
    Connect to a Bluetooth PAN (Personal Area Network) device.

    Parameters
    ----------
    device_mac : str
        MAC address of the Bluetooth device.
    hci : str
        HCI adapter name.

    Raises
    ------
    NotImplementedError
        If not on Linux.
    """
    if not IS_LINUX:
        raise NotImplementedError
    from pydbus import SystemBus  # ruff:ignore[import-outside-top-level]

    device_mac = f'dev_{device_mac.upper().replace(":", "_")}'
    device = SystemBus().get('org.bluez', f'/org/bluez/{hci}/{device_mac}')
    cast('Callable[[str], None]', device.Connect)('nap')


def pan_disconnect(device_mac: str, hci: str = 'hci0') -> None:
    """
    Disconnect from a Bluetooth PAN (Personal Area Network) device.

    Parameters
    ----------
    device_mac : str
        MAC address of the Bluetooth device.
    hci : str
        HCI adapter name.

    Raises
    ------
    NotImplementedError
        If not on Linux.
    """
    if not IS_LINUX:
        raise NotImplementedError
    from pydbus import SystemBus  # ruff:ignore[import-outside-top-level]

    device_mac = f'dev_{device_mac.upper().replace(":", "_")}'
    device = SystemBus().get('org.bluez', f'/org/bluez/{hci}/{device_mac}')
    cast('Callable[[], None]', device.Disconnect)()


def slug_rename(path: StrPath, *, no_lower: bool = False) -> StrPath:
    """
    Perform a slug rename on a file or directory.

    Parameters
    ----------
    path : StrPath
        Path to the file or directory.
    no_lower : bool
        If ``True``, do not convert to lowercase.

    Returns
    -------
    StrPath
        The new path after renaming.
    """
    path = Path(path).resolve(strict=True)
    parent = path.parent
    return path.rename(parent / slugify(path.name, no_lower=no_lower))


def patch_macos_bundle_info_plist(bundle: StrPath, **data: Any) -> None:
    """
    Patch a macOS application bundle's ``Info.plist`` with additional data.

    Parameters
    ----------
    bundle : StrPath
        Path to the ``.app`` bundle.
    **data : Any
        Key-value pairs to merge into the plist.
    """
    info_plist = Path(bundle).resolve(strict=True) / 'Contents' / 'Info.plist'
    with info_plist.open('rb') as f:
        file_data: dict[str, Any] = plistlib.load(f)
    with info_plist.open('wb') as f:
        plistlib.dump(file_data | data, f, sort_keys=False)
    info_plist.touch()


def kill_gamescope() -> None:
    """Kill all running Gamescope and gamescopereaper processes."""
    import psutil  # ruff:ignore[import-outside-top-level]

    for proc in (x for x in psutil.process_iter(('pid', 'name', 'username'))
                 if x.info['name'] in {'gamescope', 'gamescopereaper'}):
        proc.kill()


def kill_wine() -> None:
    """Kill all running Wine processes including wineserver and Wine-wrapped executables."""
    import psutil  # ruff:ignore[import-outside-top-level]

    for proc in (x for x in psutil.process_iter(('pid', 'name', 'username'))
                 if x.info['name'] in {'wineserver', 'wine-preloader', 'wine64-preloader'} or (
                     x.info['name'].lower().endswith('.exe'))):
        proc.kill()


class MultipleKeySlots(Exception):
    """Raised when a LUKS device has more than one keyslot."""
    def __init__(self, dev: str) -> None:
        super().__init__(f'Device {dev} has more than one keyslot. This is not supported.')


def reset_tpm_enrollment(uuid: str, *, dry_run: bool = True) -> None:
    """
    Reset TPM2 enrolment for a LUKS-encrypted device.

    Parameters
    ----------
    uuid : str
        UUID of the LUKS device.
    dry_run : bool
        If ``True``, only log the commands that would be run.

    Raises
    ------
    MultipleKeySlots
        If the device has more than one keyslot associated with the TPM2 token.
    """
    dev = f'/dev/disk/by-uuid/{uuid}'
    cmd = ('cryptsetup', 'luksDump', '--dump-json-metadata', dev)
    log.debug('Running: %s', ' '.join(quote(x) for x in cmd))
    info = json.loads(sp.run(cmd, check=True, capture_output=True).stdout)
    systemd_tokens = [(k, x) for k, x in info['tokens'].items() if x['type'] == 'systemd-tpm2']
    if not systemd_tokens:
        log.debug('No tokens found for device %s.', dev)
        return
    systemd_token_id = systemd_tokens[0][0]
    n_keyslots = len(info['tokens'][systemd_token_id]['keyslots'])
    if n_keyslots > 1:
        raise MultipleKeySlots(dev)
    slot = info['tokens'][systemd_token_id]['keyslots'][0]
    luks_kill_slot_cmd = ('cryptsetup', 'luksKillSlot', dev, slot)
    luks_kill_slot_cmd_quoted = ' '.join(quote(x) for x in luks_kill_slot_cmd)
    luks_token_remove_cmd = ('cryptsetup', 'token', 'remove', f'--token-id={systemd_token_id}', dev)
    luks_token_remove_cmd_quoted = ' '.join(quote(x) for x in luks_token_remove_cmd)
    cryptenroll_cmd = ('systemd-cryptenroll', '--tpm2-device=auto', dev)
    cryptenroll_cmd_quoted = ' '.join(quote(x) for x in cryptenroll_cmd)
    if dry_run:
        log.info('Would run: %s', luks_kill_slot_cmd_quoted)
        log.info('Would run: %s', luks_token_remove_cmd_quoted)
        log.info('Would run: %s', cryptenroll_cmd_quoted)
    else:
        log.debug('Running: %s', luks_kill_slot_cmd_quoted)
        sp.run(luks_kill_slot_cmd, check=True)
        log.debug('Running: %s', luks_token_remove_cmd_quoted)
        sp.run(luks_token_remove_cmd, check=True)
        log.debug('Running: %s', cryptenroll_cmd_quoted)
        sp.run(cryptenroll_cmd, check=True)
        log.info('Reset TPM enrolment for %s.', uuid)


IGNORED_GROUPS = {
    'KFileDialog Settings', 'FileDialogSize', 'Recent Files[$e]', 'Recent URLs[$e]', 'Recent Files',
    '$Version'
}
DEFAULT_FILE = Path.home() / '.config' / 'kdeglobals'
POSITION_RE = (
    r'(^(Height|Width|Window-Maximized) [0-9]+)|'
    r'((e?DP-[0-9]+|HDMI-[0-9]+(-[0-9]+)?|VNC-[0-9]+)$)|'
    r'((e?DP-[0-9]+|HDMI-[0-9]+(-[0-9]+)?|VNC-[0-9]+) (Height|Width|(X|Y)Position|Window-Maximized))|'  # ruff:ignore[line-too-long]
    r'([0-9]+x[0-9]+ screen: (Height|Width|(X|Y)Position)$)|'
    r'([0-9] screens: (Height|Width|(X|Y)Position)$)')
STATE_RE = r'^AAAA/'


def _iter_config_sections(file: StrPath) -> Iterator[tuple[str, str, str]]:
    config = configparser.ConfigParser(delimiters=('=',), interpolation=None)
    config.optionxform = str  # type: ignore[assignment]  # ty: ignore[invalid-assignment]
    try:
        config.read(file)
    except (UnicodeDecodeError, configparser.MissingSectionHeaderError, configparser.ParsingError):
        log.warning('Cannot parse "%s".', file)
        return
    for section in config.sections():
        if '][' in section:
            log.debug('Skipping unsupported section "%s".', section)
            continue
        if section in IGNORED_GROUPS:
            log.debug('Ignoring section "%s".', section)
            continue
        for key, value in config[section].items():
            if is_binary_string(value.encode()):
                log.debug('Ignoring binary value in key %s.', key)
                continue
            if re.search(POSITION_RE, key):
                log.debug('Skipping metrics key "%s".', key)
                continue
            if key == 'State' and re.search(STATE_RE, value):
                log.debug('Skipping state key.')
                continue
            if key.endswith('[$e]'):
                log.debug('Skipping special key "%s".', key)
                continue
            yield section, key, value


def get_kwriteconfig_commands(file: StrPath = DEFAULT_FILE) -> Iterator[str]:
    """
    Generate ``kwriteconfig6`` commands from a KDE configuration file.

    Parameters
    ----------
    file : StrPath
        Path to the KDE configuration file.

    Yields
    ------
    str
        A ``kwriteconfig6`` command string.
    """
    home = str(Path.home())
    file = Path(file).resolve(strict=True)
    is_default_file = file == DEFAULT_FILE
    displayed_file = re.sub(rf'^{home}/', '~/', str(file))
    for section, key, value in _iter_config_sections(file):
        type_ = None
        re.match(r'^-?[0-9]+$', value)
        try:
            is_file = '/' in value and Path(value).exists()
        except OSError:
            is_file = False
        if is_file:
            type_ = 'path'
        elif re.match(r'^(?:1|true|false|on|yes)$', value, flags=re.IGNORECASE):
            type_ = 'bool'
        elif re.match(r'^-?[0-9]+$', value):
            type_ = 'int'
        cmd: tuple[str, ...] = ('kwriteconfig6',)
        if not is_default_file:
            cmd += ('--file', displayed_file)
        if type_:
            cmd += ('--type', quote(type_))
        cmd += ('--group', quote(section), '--key', quote(key), quote(value))
        yield ' '.join(cmd)


def get_kconfig_dict(file: StrPath = DEFAULT_FILE) -> dict[str, dict[str, str | int | bool]]:
    file = Path(file).resolve(strict=True)
    ret: dict[str, dict[str, str | int | bool]] = {}
    for section, key, value_ in _iter_config_sections(file):
        value: str | int | bool
        if re.match(r'^(?:1|true|false|on|yes)$', value_, flags=re.IGNORECASE):
            value = bool(re.match(r'^(?:1|true|on|yes)', value_, flags=re.IGNORECASE))
        elif re.match(r'^-?[0-9]+$', value_):
            value = int(value_)
        else:
            value = value_
        try:
            ret[section][key] = value
        except KeyError:
            ret[section] = {key: value}
    return ret


_ATA_PORT_RE = re.compile(r'/(ata\d+)/')
_CRYPTTAB_PATH = Path('/etc/crypttab')
_DEV_MAPPER_PATH = Path('/dev/mapper')
_SYS_BLOCK_PATH = Path('/sys/block')
_UDEV_DATA_PATH = Path('/run/udev/data')
_UDEV_ESCAPE_RE = re.compile(r'\\x([0-9a-fA-F]{2})')


class Disk(NamedTuple):
    """A SCSI or SATA disk."""

    ata_port: str | None
    """libata port the disk is attached to, such as ``ata1``."""
    device_path: str
    """Path of the device relative to ``/sys/devices``."""
    mapper: str | None
    """Device-mapper device on the disk or one of its partitions, such as ``/dev/mapper/root``."""
    model: str | None
    """Model as udev reports it."""
    name: str
    """Kernel name, such as ``sda``."""
    serial: str | None
    """Serial number as udev reports it."""
    size: int | None
    """Size in bytes, or ``None`` if the disk does not report a medium or the size is unreadable."""


def _udev_properties(block: Path, udev_data: Path) -> dict[str, str]:
    try:
        lines = (udev_data / f'b{(block / "dev").read_text(encoding="utf-8").strip()}').read_text(
            encoding='utf-8').splitlines()
    except OSError:
        return {}
    return dict(line[2:].split('=', 1) for line in lines if line.startswith('E:') and '=' in line)


def _mapper(block: Path) -> str | None:
    for holders in (block / 'holders', *(partition / 'holders'
                                         for partition in sorted(block.glob(f'{block.name}*')))):
        for holder in sorted(holders.glob('dm-*')):
            with suppress(OSError):
                return f'/dev/mapper/{(holder / "dm" / "name").read_text(encoding="utf-8").strip()}'
    return None


def _disk(block: Path, udev_data: Path) -> Disk:
    resolved = str(block.resolve())
    properties = _udev_properties(block, udev_data)
    model = properties.get('ID_MODEL_ENC')
    try:
        # The size file counts 512-byte sectors regardless of the logical sector size.
        size = int((block / 'size').read_text(encoding='utf-8')) * 512
    except (OSError, ValueError):
        size = 0
    return Disk(ata_port=(match[1] if (match := _ATA_PORT_RE.search(resolved)) else None),
                device_path=resolved.split('/devices/', 1)[-1],
                mapper=_mapper(block),
                model=(_UDEV_ESCAPE_RE.sub(lambda m: chr(int(m[1], 16)), model).strip()
                       if model else properties.get('ID_MODEL')),
                name=block.name,
                serial=properties.get('ID_SERIAL_SHORT'),
                size=size or None)


def get_disks(sys_block: Path = _SYS_BLOCK_PATH,
              udev_data: Path = _UDEV_DATA_PATH) -> Iterator[Disk]:
    """
    Get SCSI and SATA disks (``sd*``) sorted by device path.

    Disk information is read from sysfs and the udev database. Privileges are not required. Model
    and serial number are ``None`` when udev does not have a record of the disk.

    Parameters
    ----------
    sys_block : Path
        The ``/sys/block`` directory.
    udev_data : Path
        The udev database directory.

    Yields
    ------
    Disk
        Each disk.
    """
    yield from sorted((_disk(block, udev_data) for block in sys_block.glob('sd*')),
                      key=lambda disk: disk.device_path)


class DeadLUKSEntry(NamedTuple):
    """A ``crypttab`` entry whose LUKS container cannot be read."""

    is_open: bool
    """
    Whether the mapping is still open.

    An open mapping over a container that blkid no longer detects uses a master key stored only in
    the kernel. The mapping works until the next reboot. After a reboot, the volume cannot be
    opened again.
    """
    name: str
    """Mapping name."""
    uuid: str
    """UUID of the LUKS container."""


def live_luks_uuids() -> frozenset[str]:
    """
    Get the UUIDs of every readable LUKS container.

    Every disk is probed with the ``blkid`` cache bypassed. Symbolic links under
    ``/dev/disk/by-uuid`` are not used. udev refreshes them only on a uevent, and they remain after
    a header becomes unreadable. Without root privileges ``blkid`` cannot open the disks and the
    result is empty.

    Returns
    -------
    frozenset[str]
        The UUIDs.

    Raises
    ------
    FileNotFoundError
        If ``blkid`` is not installed.
    subprocess.CalledProcessError
        If ``blkid`` fails.
    """  # ruff: ignore[docstring-extraneous-exception]
    command = ('blkid', '-c', '/dev/null', '-o', 'value', '-s', 'UUID', '-t', 'TYPE=crypto_LUKS')
    result = sp.run(command, capture_output=True, check=False, text=True)
    # blkid exits with 2 when no device matches.
    if result.returncode not in {0, 2}:
        raise sp.CalledProcessError(result.returncode, command, result.stdout, result.stderr)
    return frozenset(result.stdout.split())


def dead_luks_entries(crypttab: Path = _CRYPTTAB_PATH,
                      mapper: Path = _DEV_MAPPER_PATH) -> Iterator[DeadLUKSEntry]:
    """
    Get the ``crypttab`` entries specified by UUID whose LUKS container cannot be read.

    Parameters
    ----------
    crypttab : Path
        The ``crypttab`` file.
    mapper : Path
        The device-mapper directory.

    Yields
    ------
    DeadLUKSEntry
        Each entry whose container UUID is not returned by :py:func:`live_luks_uuids`.

    Raises
    ------
    FileNotFoundError
        If ``crypttab`` does not exist or ``blkid`` is not installed.
    subprocess.CalledProcessError
        If ``blkid`` fails.
    """  # ruff: ignore[docstring-extraneous-exception]
    lines = crypttab.read_text(encoding='utf-8').splitlines()
    live = live_luks_uuids()
    for line in lines:
        match line.split():
            case [name, device, *_] if not name.startswith('#') and device.startswith('UUID='):
                if (uuid := device.removeprefix('UUID=').strip('"')) not in live:
                    yield DeadLUKSEntry(is_open=(mapper / name).exists(), name=name, uuid=uuid)
            case _:
                pass
