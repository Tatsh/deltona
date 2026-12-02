"""
Read-only access to a LevelDB database directory.

Chrome stores Local Storage, Session Storage, IndexedDB, extension storage, and several other
stores in LevelDB. The reader parses the on-disk files (the ``MANIFEST``, write-ahead logs, and
sorted tables) without taking the database lock and works while the browser is running.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING
import errno
import logging
import os
import re
import struct

if TYPE_CHECKING:
    from collections.abc import Iterator

    from deltona.typing import StrPath

__all__ = ('InvalidLevelDB', 'LevelDBRecord', 'is_leveldb', 'read_leveldb', 'snappy_decompress')

log = logging.getLogger(__name__)

_BLOCK_SIZE = 32768
_LOG_HEADER_SIZE = 7
_FOOTER_SIZE = 48
_TABLE_MAGIC = 0xDB4775248B80FB57
_BLOCK_TRAILER_SIZE = 5
_BATCH_HEADER_SIZE = 12
_INTERNAL_KEY_TRAILER_SIZE = 8
_RESTART_SIZE = 4
_SNAPPY_LONG_LITERAL = 60
_TYPE_DELETION, _TYPE_VALUE = 0, 1
_FILE_NUMBER_RE = re.compile(r'^(?P<number>\d+)\.(?P<extension>ldb|log|sst)$')


class InvalidLevelDB(Exception):
    """Raised when a LevelDB file is truncated or malformed."""


@dataclass(frozen=True)
class LevelDBRecord:
    """A key and its current, undeleted value in a LevelDB database."""

    key: bytes
    """The user key."""
    sequence: int
    """Sequence number of the write that produced the value."""
    value: bytes
    """The stored value."""


def _varint(data: bytes | memoryview, offset: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if offset >= len(data):
            msg = 'Truncated varint.'
            raise InvalidLevelDB(msg)
        byte = data[offset]
        offset += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, offset
        shift += 7


def _length_prefixed(data: bytes | memoryview, offset: int) -> tuple[bytes, int]:
    length, offset = _varint(data, offset)
    if offset + length > len(data):
        msg = 'Truncated length-prefixed slice.'
        raise InvalidLevelDB(msg)
    return bytes(data[offset:offset + length]), offset + length


def snappy_decompress(data: bytes) -> bytes:
    """
    Decompress a raw (unframed) Snappy block.

    Parameters
    ----------
    data : bytes
        The compressed block.

    Returns
    -------
    bytes
        The decompressed data.

    Raises
    ------
    InvalidLevelDB
        If the block is malformed.
    """
    length, offset = _varint(data, 0)
    out = bytearray()
    while offset < len(data):
        tag = data[offset]
        offset += 1
        match tag & 3:
            case 0:
                size = tag >> 2
                if size >= _SNAPPY_LONG_LITERAL:
                    extra = size - _SNAPPY_LONG_LITERAL + 1
                    size = int.from_bytes(data[offset:offset + extra], 'little')
                    offset += extra
                size += 1
                out += data[offset:offset + size]
                offset += size
                continue
            case 1:
                size, width, high = ((tag >> 2) & 7) + 4, 1, (tag >> 5) << 8
            case 2:
                size, width, high = (tag >> 2) + 1, 2, 0
            case _:
                size, width, high = (tag >> 2) + 1, 4, 0
        if offset + width > len(data):
            msg = 'Truncated Snappy copy offset.'
            raise InvalidLevelDB(msg)
        distance = high | int.from_bytes(data[offset:offset + width], 'little')
        offset += width
        if distance == 0 or distance > len(out):
            msg = 'Invalid Snappy copy offset.'
            raise InvalidLevelDB(msg)
        start = len(out) - distance
        if size <= distance:
            out += out[start:start + size]
        else:
            for i in range(size):
                out.append(out[start + i])
    if len(out) != length:
        msg = 'Snappy block length mismatch.'
        raise InvalidLevelDB(msg)
    return bytes(out)


def _decompress(block: bytes, compression: int) -> bytes:
    match compression:
        case 0:
            return block
        case 1:
            return snappy_decompress(block)
        case 2:
            try:
                zstd = import_module('compression.zstd')
            except ImportError as e:
                msg = 'Zstandard blocks require Python 3.14 or later.'
                raise InvalidLevelDB(msg) from e
            return bytes(zstd.decompress(block))
        case _:
            msg = f'Unknown block compression type {compression}.'
            raise InvalidLevelDB(msg)


def _log_records(data: bytes) -> Iterator[bytes]:
    # ponytail: CRC32C checksums are not verified. The standard library does not implement CRC32C.
    # A torn tail record ends the iteration instead.
    pending = bytearray()
    in_fragment = False
    offset = 0
    while offset + _LOG_HEADER_SIZE <= len(data):
        block_remaining = _BLOCK_SIZE - offset % _BLOCK_SIZE
        if block_remaining < _LOG_HEADER_SIZE:
            offset += block_remaining
            continue
        length, record_type = struct.unpack_from('<HB', data, offset + 4)
        start = offset + _LOG_HEADER_SIZE
        end = start + length
        if end > len(data) or length > block_remaining - _LOG_HEADER_SIZE:
            return
        offset = end
        match record_type:
            case 1:
                in_fragment = False
                yield data[start:end]
            case 2:
                pending = bytearray(data[start:end])
                in_fragment = True
            case 3 if in_fragment:
                pending += data[start:end]
            case 4 if in_fragment:
                pending += data[start:end]
                in_fragment = False
                yield bytes(pending)
            case _:
                in_fragment = False


def _write_batch(batch: bytes) -> Iterator[tuple[bytes, int, int, bytes]]:
    if len(batch) < _BATCH_HEADER_SIZE:
        msg = 'Truncated write batch.'
        raise InvalidLevelDB(msg)
    sequence, count = struct.unpack_from('<QI', batch)
    offset = _BATCH_HEADER_SIZE
    for i in range(count):
        if offset >= len(batch):
            msg = 'Write batch has fewer records than its header count.'
            raise InvalidLevelDB(msg)
        record_type = batch[offset]
        key, offset = _length_prefixed(batch, offset + 1)
        value = b''
        if record_type == _TYPE_VALUE:
            value, offset = _length_prefixed(batch, offset)
        elif record_type != _TYPE_DELETION:
            msg = f'Unknown write batch record type {record_type}.'
            raise InvalidLevelDB(msg)
        yield key, sequence + i, record_type, value


def _block_entries(block: bytes) -> Iterator[tuple[bytes, bytes]]:
    if len(block) < _RESTART_SIZE:
        msg = 'Block is shorter than its restart count.'
        raise InvalidLevelDB(msg)
    restart_count = struct.unpack_from('<I', block, len(block) - _RESTART_SIZE)[0]
    limit = len(block) - _RESTART_SIZE * (restart_count + 1)
    offset = 0
    key = b''
    while offset < limit:
        shared, offset = _varint(block, offset)
        unshared, offset = _varint(block, offset)
        value_length, offset = _varint(block, offset)
        key = key[:shared] + block[offset:offset + unshared]
        offset += unshared
        yield key, block[offset:offset + value_length]
        offset += value_length


def _read_block(data: bytes, handle: bytes) -> bytes:
    block_offset, position = _varint(handle, 0)
    size, _ = _varint(handle, position)
    if block_offset + size + _BLOCK_TRAILER_SIZE > len(data):
        msg = 'Block handle points past the end of the table.'
        raise InvalidLevelDB(msg)
    return _decompress(data[block_offset:block_offset + size], data[block_offset + size])


def _table_entries(data: bytes) -> Iterator[tuple[bytes, int, int, bytes]]:
    if len(data) < _FOOTER_SIZE or struct.unpack_from('<Q', data, len(data) - 8)[0] != _TABLE_MAGIC:
        msg = 'Missing table magic number.'
        raise InvalidLevelDB(msg)
    footer = data[-_FOOTER_SIZE:]
    _, position = _varint(footer, 0)
    _, position = _varint(footer, position)
    index_handle = footer[position:]
    for _, data_handle in _block_entries(_read_block(data, index_handle)):
        for internal_key, value in _block_entries(_read_block(data, data_handle)):
            if len(internal_key) < _INTERNAL_KEY_TRAILER_SIZE:
                msg = 'Internal key is shorter than 8 bytes.'
                raise InvalidLevelDB(msg)
            trailer = int.from_bytes(internal_key[-_INTERNAL_KEY_TRAILER_SIZE:], 'little')
            yield internal_key[:-_INTERNAL_KEY_TRAILER_SIZE], trailer >> 8, trailer & 0xFF, value


def _manifest_files(directory: Path) -> tuple[set[int], int] | None:
    current = directory / 'CURRENT'
    try:
        manifest = directory / current.read_text(encoding='utf-8').strip()
        data = manifest.read_bytes()
    except OSError:
        return None
    live: set[int] = set()
    log_number = 0
    for edit in _log_records(data):
        offset = 0
        while offset < len(edit):
            tag, offset = _varint(edit, offset)
            match tag:
                case 1:
                    _, offset = _length_prefixed(edit, offset)
                case 2:
                    log_number, offset = _varint(edit, offset)
                case 3 | 4 | 9:
                    _, offset = _varint(edit, offset)
                case 5:
                    _, offset = _varint(edit, offset)
                    _, offset = _length_prefixed(edit, offset)
                case 6:
                    _, offset = _varint(edit, offset)
                    number, offset = _varint(edit, offset)
                    live.discard(number)
                case 7:
                    _, offset = _varint(edit, offset)
                    number, offset = _varint(edit, offset)
                    _, offset = _varint(edit, offset)
                    _, offset = _length_prefixed(edit, offset)
                    _, offset = _length_prefixed(edit, offset)
                    live.add(number)
                case _:
                    log.debug('Unknown `MANIFEST` tag %d in `%s`.', tag, manifest)
                    return None
    return live, log_number


def is_leveldb(path: StrPath) -> bool:
    """
    Determine whether a directory looks like a LevelDB database.

    Parameters
    ----------
    path : StrPath
        Path to the directory.

    Returns
    -------
    bool
        ``True`` if the directory has a ``CURRENT`` file and at least one ``MANIFEST-*`` file.
    """
    directory = Path(path)
    return (directory / 'CURRENT').is_file() and any(directory.glob('MANIFEST-*'))


def _database_files(directory: Path) -> list[tuple[int, Path]]:
    found = {
        int(match['number']): child
        for child in directory.iterdir() if (match := _FILE_NUMBER_RE.match(child.name))
    }
    if (manifest := _manifest_files(directory)) is None:
        log.debug('Could not read the `MANIFEST` of `%s`. Reading every table and log.', directory)
        return sorted(found.items())
    live, log_number = manifest
    return sorted((number, path) for number, path in found.items()
                  if number in live or (path.suffix == '.log' and number >= log_number))


def read_leveldb(path: StrPath) -> Iterator[LevelDBRecord]:
    """
    Read every undeleted record in a LevelDB database.

    For each key, the value with the highest sequence number is used, and keys whose newest write is
    a deletion are omitted. Files listed by the ``MANIFEST`` are read, along with write-ahead logs
    that have not yet been compacted. If the ``MANIFEST`` cannot be read, every table and log in
    the directory is read instead.

    Parameters
    ----------
    path : StrPath
        Path to the database directory.

    Yields
    ------
    LevelDBRecord
        Records sorted by bytewise key order. Databases created with a custom comparator, such
        as IndexedDB, are still returned in bytewise order.

    Raises
    ------
    FileNotFoundError
        If ``path`` is not a directory.
    """
    directory = Path(path)
    if not directory.is_dir():
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(directory))
    newest: dict[bytes, tuple[int, int, bytes]] = {}
    for _, file in _database_files(directory):
        try:
            data = file.read_bytes()
        except FileNotFoundError:
            log.debug('`%s` was removed before it could be read.', file)
            continue
        entries = (_table_entries(data) if file.suffix != '.log' else
                   (entry for batch in _log_records(data) for entry in _write_batch(batch)))
        try:
            for key, sequence, record_type, value in entries:
                if key not in newest or newest[key][0] < sequence:
                    newest[key] = (sequence, record_type, value)
        except InvalidLevelDB:
            log.warning('Skipping the remainder of malformed file `%s`.', file)
    for key in sorted(newest):
        sequence, record_type, value = newest[key]
        if record_type == _TYPE_VALUE:
            yield LevelDBRecord(key=key, sequence=sequence, value=value)
