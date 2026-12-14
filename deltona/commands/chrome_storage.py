"""
Storage subcommands of ``chrome-dump``.

The subcommands read Local Storage, Session Storage, extension storage, IndexedDB, and LevelDB.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, get_args

import click

from deltona.chrome.storage import (
    leveldb_databases,
    read_extension_storage,
    read_indexeddb,
    read_leveldb_records,
    read_local_storage,
    read_local_storage_metadata,
    read_session_storage,
)
from deltona.chrome.typing import ExtensionStorageArea
from deltona.commands.chrome_common import (
    echo_json,
    echo_rows,
    json_option,
    pass_user_data,
    profile_option,
    resolve_profile,
)

if TYPE_CHECKING:
    from deltona.chrome import ChromeUserData

__all__ = ('dump_leveldb', 'list_extension_storage', 'list_indexeddb', 'list_leveldb',
           'list_local_storage', 'list_session_storage')

_origin_option = click.option('-o',
                              '--origin',
                              help='Only show items whose storage key includes this text.')


@click.command()
@click.option('-m', '--metadata', is_flag=True, help='Show per-origin size and timestamps.')
@_origin_option
@json_option
@profile_option
@pass_user_data
def list_local_storage(user_data: ChromeUserData,
                       profile_name: str = 'Default',
                       origin: str | None = None,
                       *,
                       as_json: bool = False,
                       metadata: bool = False) -> None:
    """Dump a profile's Local Storage."""  # ruff:ignore[undocumented-raised-exception]
    profile = resolve_profile(user_data, profile_name)
    try:
        records = list(
            read_local_storage_metadata(profile.path) if metadata else read_local_storage(profile.
                                                                                          path))
    except FileNotFoundError as e:
        click.echo(f"No Local Storage database exists for '{profile.directory}'. {e}", err=True)
        raise click.Abort from e
    echo_rows((r for r in records if not origin or origin in r['storage_key']),
              as_json=as_json,
              title=f'Local Storage{" metadata" if metadata else ""} in {profile.directory}')


@click.command()
@_origin_option
@json_option
@profile_option
@pass_user_data
def list_session_storage(user_data: ChromeUserData,
                         profile_name: str = 'Default',
                         origin: str | None = None,
                         *,
                         as_json: bool = False) -> None:
    """Dump a profile's Session Storage."""  # ruff:ignore[undocumented-raised-exception]
    profile = resolve_profile(user_data, profile_name)
    try:
        records = read_session_storage(profile.path)
    except FileNotFoundError as e:
        click.echo(f"No Session Storage database exists for '{profile.directory}'. {e}", err=True)
        raise click.Abort from e
    echo_rows((r for r in records if not origin or origin in (r['storage_key'] or '')),
              as_json=as_json,
              title=f'Session Storage in {profile.directory}')


@click.command()
@click.option('-a',
              '--area',
              default='local',
              help='Storage area to read.',
              show_default=True,
              type=click.Choice(get_args(ExtensionStorageArea)))
@click.option('-i', '--id', 'extension_id', help='Show only the extension with this ID.')
@json_option
@profile_option
@pass_user_data
def list_extension_storage(user_data: ChromeUserData,
                           profile_name: str = 'Default',
                           area: ExtensionStorageArea = 'local',
                           extension_id: str | None = None,
                           *,
                           as_json: bool = False) -> None:
    """Dump the `chrome.storage` data of a profile's extensions."""
    profile = resolve_profile(user_data, profile_name)
    echo_rows(read_extension_storage(profile.path, area, extension_id),
              as_json=as_json,
              title=f'Extension {area} storage in {profile.directory}')


@click.command()
@json_option
@profile_option
@pass_user_data
def list_indexeddb(user_data: ChromeUserData,
                   profile_name: str = 'Default',
                   *,
                   as_json: bool = False) -> None:
    """List a profile's IndexedDB databases and object stores."""
    profile = resolve_profile(user_data, profile_name)
    records = read_indexeddb(profile.path)
    if as_json:
        echo_json(records)
        return
    echo_rows(({
        'directory': database['directory'],
        'database': database['name'],
        'object_store': store['name'],
        'records': store['record_count']
    } for database in records for store in database['object_stores'] or [{
        'name': None,
        'record_count': None
    }]),
              as_json=False,
              title=f'IndexedDB in {profile.directory}')


@click.command()
@json_option
@profile_option
@pass_user_data
def list_leveldb(user_data: ChromeUserData,
                 profile_name: str = 'Default',
                 *,
                 as_json: bool = False) -> None:
    """List every LevelDB database in a profile."""
    profile = resolve_profile(user_data, profile_name)
    echo_rows(leveldb_databases(profile.path),
              as_json=as_json,
              title=f'LevelDB databases in {profile.directory}')


@click.command()
@click.argument('database', type=click.Path(file_okay=False, path_type=Path))
@click.option('-k', '--key-prefix', help='Only show keys that start with this text.')
@json_option
@profile_option
@pass_user_data
def dump_leveldb(user_data: ChromeUserData,
                 database: Path,
                 profile_name: str = 'Default',
                 key_prefix: str | None = None,
                 *,
                 as_json: bool = False) -> None:
    """
    Dump every record of a LevelDB database.

    DATABASE is a directory relative to the profile, such as `Local Storage/leveldb`, or an
    absolute path.
    """  # ruff:ignore[undocumented-raised-exception]
    path = database if database.is_absolute() else resolve_profile(user_data,
                                                                   profile_name).path / database
    prefix = key_prefix.encode() if key_prefix else b''
    try:
        records = [
            r for r in read_leveldb_records(path)
            if (r['key'] if isinstance(r['key'], bytes) else r['key'].encode()).startswith(prefix)
        ]
    except FileNotFoundError as e:
        click.echo(f"'{path}' is not a LevelDB database.", err=True)
        raise click.Abort from e
    echo_rows(records, as_json=as_json, title=str(path))
