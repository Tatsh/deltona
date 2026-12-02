"""
Read a profile's LevelDB-backed storage.

Supported stores are Local Storage, Session Storage, extension storage, and IndexedDB.
"""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any
import errno
import json
import logging
import os
import stat

from .core import webkit_timestamp_to_datetime
from .leveldb import InvalidLevelDB, _varint, is_leveldb, read_leveldb

if TYPE_CHECKING:
    from collections.abc import Iterator

    from deltona.typing import StrPath

    from .typing import ExtensionStorageArea

__all__ = ('EXTENSION_STORAGE_DIRECTORIES', 'decode_bytes', 'leveldb_databases',
           'read_extension_storage', 'read_indexeddb', 'read_leveldb_records', 'read_local_storage',
           'read_local_storage_metadata', 'read_session_storage')

log = logging.getLogger(__name__)

EXTENSION_STORAGE_DIRECTORIES: dict[ExtensionStorageArea, str] = {
    'local': 'Local Extension Settings',
    'managed': 'Managed Extension Settings',
    'sync': 'Sync Extension Settings'
}
"""
Profile subdirectories that back each ``chrome.storage`` area.

:meta hide-value:
"""
_IDB_OBJECT_STORE_DATA_INDEX = 1


def decode_bytes(data: bytes) -> str | bytes:
    """
    Decode bytes as UTF-8 text when possible.

    Parameters
    ----------
    data : bytes
        The bytes.

    Returns
    -------
    str | bytes
        The text, or ``data`` unchanged if ``data`` is not valid UTF-8 or the text has
        non-printable characters other than tabs and line breaks.
    """
    try:
        text = data.decode()
    except UnicodeDecodeError:
        return data
    return text if all(c.isprintable() or c in '\t\n\r' for c in text) else data


def _decode_prefixed_string(data: bytes) -> tuple[str, str]:
    match data[:1]:
        case b'\x00':
            return data[1:].decode('utf-16-le', errors='replace'), 'utf-16-le'
        case b'\x01':
            return data[1:].decode('latin-1'), 'latin-1'
        case _:
            msg = f'Unknown string format byte {data[:1]!r}.'
            raise InvalidLevelDB(msg)


def _protobuf_varints(data: bytes) -> dict[int, int]:
    # Only the varint fields of the small metadata messages are needed.
    fields: dict[int, int] = {}
    offset = 0
    while offset < len(data):
        tag, offset = _varint(data, offset)
        if tag & 7 != 0:
            break
        fields[tag >> 3], offset = _varint(data, offset)
    return fields


def read_local_storage(path: StrPath) -> Iterator[dict[str, Any]]:
    """
    Read every Local Storage item in a profile.

    Keys are stored as ``_<storage key>``, a NUL byte, a format byte, and the script key. The value
    also begins with a format byte (``0`` for UTF-16LE and ``1`` for Latin-1).

    Parameters
    ----------
    path : StrPath
        Path to the profile directory.

    Yields
    ------
    dict[str, Any]
        The ``storage_key`` (usually an origin), ``key``, ``value``, and value ``encoding``.

    Raises
    ------
    FileNotFoundError
        If the profile has no ``Local Storage/leveldb`` database.
    """
    if not is_leveldb(directory := Path(path) / 'Local Storage' / 'leveldb'):
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(directory))
    for record in read_leveldb(directory):
        if not record.key.startswith(b'_') or b'\x00' not in record.key:
            continue
        storage_key, _, script_key = record.key[1:].partition(b'\x00')
        try:
            key, _ = _decode_prefixed_string(script_key)
            value, encoding = _decode_prefixed_string(record.value)
        except InvalidLevelDB:
            log.debug('Skipping malformed Local Storage record `%r`.', record.key)
            continue
        yield {
            'storage_key': storage_key.decode(errors='replace'),
            'key': key,
            'value': value,
            'encoding': encoding
        }


def read_local_storage_metadata(path: StrPath) -> list[dict[str, Any]]:
    """
    Read the per-origin Local Storage metadata of a profile.

    Parameters
    ----------
    path : StrPath
        Path to the profile directory.

    Returns
    -------
    list[dict[str, Any]]
        One record per storage key with ``last_modified``, ``size`` in bytes (both from
        ``META:``), and ``last_accessed`` (from ``METAACCESS:``). Absent fields are ``None``.

    Raises
    ------
    FileNotFoundError
        If the profile has no ``Local Storage/leveldb`` database.
    """
    records: dict[str, dict[str, Any]] = {}
    if not is_leveldb(directory := Path(path) / 'Local Storage' / 'leveldb'):
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(directory))
    for record in read_leveldb(directory):
        prefix, _, storage_key = record.key.partition(b':')
        if prefix not in {b'META', b'METAACCESS'}:
            continue
        try:
            fields = _protobuf_varints(record.value)
        except InvalidLevelDB:
            log.debug('Skipping malformed metadata `%r`.', record.key)
            continue
        entry = records.setdefault(decoded_key := storage_key.decode(errors='replace'), {
            'storage_key': decoded_key,
            'last_modified': None,
            'size': None,
            'last_accessed': None
        })
        if prefix == b'META':
            entry['last_modified'] = webkit_timestamp_to_datetime(fields.get(1))
            entry['size'] = fields.get(2)
        else:
            entry['last_accessed'] = webkit_timestamp_to_datetime(fields.get(1))
    return [records[key] for key in sorted(records)]


def read_session_storage(path: StrPath) -> list[dict[str, Any]]:
    """
    Read every Session Storage item in a profile.

    ``namespace-<namespace>-<storage key>`` records map a tab's namespace and origin to a map ID
    stored as ASCII digits. ``map-<map ID>-<script key>`` records store an item, with the script
    key as UTF-8 inside the LevelDB key and the value as UTF-16LE. Cloned tabs share a map until
    one tab writes to it.

    Parameters
    ----------
    path : StrPath
        Path to the profile directory.

    Returns
    -------
    list[dict[str, Any]]
        One record per item per namespace with ``namespace``, ``storage_key``, ``map_id``, ``key``,
        and ``value``. Items in a map that no namespace references have ``namespace`` and
        ``storage_key`` set to ``None``.

    Raises
    ------
    FileNotFoundError
        If the profile has no ``Session Storage`` database.
    """
    owners: dict[int, list[tuple[str, str]]] = {}
    items: list[tuple[int, str, str]] = []
    if not is_leveldb(directory := Path(path) / 'Session Storage'):
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(directory))
    for record in read_leveldb(directory):
        key = record.key.decode(errors='replace')
        kind, _, rest = key.partition('-')
        first, separator, second = rest.partition('-')
        if not separator:
            continue
        if kind == 'namespace':
            with suppress(ValueError):
                owners.setdefault(int(record.value), []).append((first, second))
        elif kind == 'map':
            map_id, script_key = first, second
            # The record with an empty script key is the map's reference count, not an item.
            if script_key and map_id.isdigit():
                items.append(
                    (int(map_id), script_key, record.value.decode('utf-16-le', errors='replace')))
    return [{
        'namespace': namespace,
        'storage_key': storage_key,
        'map_id': map_id,
        'key': key,
        'value': value
    } for map_id, key, value in items
            for namespace, storage_key in owners.get(map_id, [(None, None)])]


def read_extension_storage(path: StrPath,
                           area: ExtensionStorageArea = 'local',
                           extension_id: str | None = None) -> Iterator[dict[str, Any]]:
    """
    Read the ``chrome.storage`` data of a profile's extensions.

    Each extension has a separate LevelDB database with UTF-8 keys and JSON values.

    Parameters
    ----------
    path : StrPath
        Path to the profile directory.
    area : ExtensionStorageArea
        The storage area.
    extension_id : str | None
        Restrict to one extension.

    Yields
    ------
    dict[str, Any]
        The ``extension_id``, ``key``, and parsed ``value``. A value that is not valid JSON is
        returned as text.
    """
    root = Path(path) / EXTENSION_STORAGE_DIRECTORIES[area]
    if not root.is_dir():
        return
    directories = ((root / extension_id,) if extension_id else sorted(root.iterdir()))
    for directory in directories:
        if not is_leveldb(directory):
            continue
        for record in read_leveldb(directory):
            text = record.value.decode(errors='replace')
            value: Any = text
            with suppress(ValueError):
                value = json.loads(text)
            yield {
                'extension_id': directory.name,
                'key': record.key.decode(errors='replace'),
                'value': value
            }


def _idb_key_prefix(key: bytes) -> tuple[int, int, int, int]:
    if not key:
        msg = 'Empty IndexedDB key.'
        raise InvalidLevelDB(msg)
    sizes = (((key[0] >> 5) & 7) + 1, ((key[0] >> 2) & 7) + 1, (key[0] & 3) + 1)
    offset = 1
    ids = []
    for size in sizes:
        if offset + size > len(key):
            msg = 'Truncated IndexedDB key prefix.'
            raise InvalidLevelDB(msg)
        ids.append(int.from_bytes(key[offset:offset + size], 'little'))
        offset += size
    return ids[0], ids[1], ids[2], offset


def _idb_string(data: bytes, offset: int) -> tuple[str, int]:
    length, offset = _varint(data, offset)
    end = offset + 2 * length
    if end > len(data):
        msg = 'Truncated IndexedDB string.'
        raise InvalidLevelDB(msg)
    return data[offset:end].decode('utf-16-be', errors='replace'), end


def _idb_record(key: bytes, value: bytes) -> tuple[str, int, int, dict[str, Any]] | None:
    database_id, store_id, index_id, offset = _idb_key_prefix(key)
    if index_id == _IDB_OBJECT_STORE_DATA_INDEX and store_id:
        return 'data', database_id, store_id, {}
    if store_id or index_id or offset >= len(key):
        return None
    match database_id, key[offset]:
        case 0, 201:  # DatabaseNameKey in the global metadata.
            origin, position = _idb_string(key, offset + 1)
            name, _ = _idb_string(key, position)
            new_id, _ = _varint(value, 0)
            return 'database', new_id, 0, {'id': new_id, 'name': name, 'origin': origin}
        case owner, 200 if owner:  # ObjectStoreNamesKey in a database's metadata.
            name, _ = _idb_string(key, offset + 1)
            new_id, _ = _varint(value, 0)
            return 'store', owner, new_id, {'id': new_id, 'name': name}
        case _:
            return None


def _read_indexeddb_database(directory: Path) -> list[dict[str, Any]]:
    databases: dict[int, dict[str, Any]] = {}
    stores: dict[tuple[int, int], dict[str, Any]] = {}
    counts: dict[tuple[int, int], int] = {}
    for record in read_leveldb(directory):
        try:
            decoded = _idb_record(record.key, record.value)
        except InvalidLevelDB:
            log.debug('Skipping malformed IndexedDB key `%r` in `%s`.', record.key, directory)
            continue
        match decoded:
            case ('data', database_id, store_id, _):
                counts[database_id, store_id] = counts.get((database_id, store_id), 0) + 1
            case ('database', database_id, _, entry):
                databases[database_id] = entry
            case ('store', database_id, store_id, entry):
                stores[database_id, store_id] = entry
    return [{
        **database, 'object_stores': [{
            **store, 'record_count': counts.get((database_id, store_id), 0)
        } for (owner, store_id), store in sorted(stores.items()) if owner == database_id]
    } for database_id, database in sorted(databases.items())]


def read_indexeddb(path: StrPath) -> list[dict[str, Any]]:
    """
    Read the IndexedDB databases and object stores of a profile.

    Record values are serialised by V8 and are not decoded. Only names, IDs, and record counts are
    reported.

    Parameters
    ----------
    path : StrPath
        Path to the profile directory.

    Returns
    -------
    list[dict[str, Any]]
        One record per database with ``directory`` (the ``*.indexeddb.leveldb`` directory name),
        ``origin``, ``name``, ``id``, and ``object_stores``. Each object store has ``id``,
        ``name``, and ``record_count``.
    """
    root = Path(path) / 'IndexedDB'
    if not root.is_dir():
        return []
    return [{
        'directory': directory.name,
        **database
    } for directory in sorted(root.glob('*.indexeddb.leveldb')) if is_leveldb(directory)
            for database in _read_indexeddb_database(directory)]


def _file_size(path: Path) -> int:
    # Chrome deletes files during compaction.
    try:
        status = path.stat()
    except FileNotFoundError:
        return 0
    return status.st_size if stat.S_ISREG(status.st_mode) else 0


def leveldb_databases(path: StrPath) -> Iterator[dict[str, Any]]:
    """
    Find every LevelDB database under a profile directory.

    Parameters
    ----------
    path : StrPath
        Path to the profile directory.

    Yields
    ------
    dict[str, Any]
        The ``path`` relative to the profile and the total ``size`` in bytes of the database files.
    """
    root = Path(path)
    for current in sorted(c.parent for c in root.rglob('CURRENT')):
        if is_leveldb(current):
            yield {
                'path': str(current.relative_to(root)),
                'size': sum(_file_size(f) for f in current.iterdir())
            }


def read_leveldb_records(path: StrPath) -> Iterator[dict[str, Any]]:
    """
    Read every undeleted record of an arbitrary LevelDB database.

    Parameters
    ----------
    path : StrPath
        Path to the database directory.

    Yields
    ------
    dict[str, Any]
        The ``key`` and ``value``, each decoded as text by :py:func:`decode_bytes` when possible,
        and the write ``sequence`` number.

    Raises
    ------
    FileNotFoundError
        If ``path`` is not a LevelDB database.
    """
    if not is_leveldb(path):
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
    for record in read_leveldb(path):
        yield {
            'key': decode_bytes(record.key),
            'value': decode_bytes(record.value),
            'sequence': record.sequence
        }
