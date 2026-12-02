"""Tests for the LevelDB reader."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from deltona.chrome.leveldb import InvalidLevelDB, is_leveldb, read_leveldb, snappy_decompress

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

    from .conftest import FakeChromeUserData


def _record(record_type: int, payload: bytes) -> bytes:
    return b'\x00' * 4 + len(payload).to_bytes(2, 'little') + bytes((record_type,)) + payload


def _batch(sequence: int, *records: tuple[bytes, bytes]) -> bytes:
    out = sequence.to_bytes(8, 'little') + len(records).to_bytes(4, 'little')
    for key, value in records:
        out += b'\x01' + bytes((len(key),)) + key + bytes((len(value),)) + value
    return out


@pytest.mark.parametrize(('compressed', 'expected'), [
    (b'\x08\x0cabcd\x01\x04', b'abcdabcd'),
    (b'\x08\x0cabcd\x0e\x04\x00', b'abcdabcd'),
    (b'\x08\x0cabcd\x0f\x04\x00\x00\x00', b'abcdabcd'),
    (b'\x05\x00a\x01\x01', b'aaaaa'),
    (b'\x46\xf0\x45' + b'x' * 70, b'x' * 70),
    (b'\x00', b''),
])
def test_snappy_decompress(compressed: bytes, expected: bytes) -> None:
    assert snappy_decompress(compressed) == expected


@pytest.mark.parametrize('compressed', [
    b'\x08\x0cabcd\x01\x09', b'\x09\x0cabcd\x01\x04', b'\x80', b'\x05\x00a\x01',
    b'\x08\x0cabcd\x0e\x04', b'\x08\x0cabcd\x0f\x04\x00'
])
def test_snappy_decompress_invalid(compressed: bytes) -> None:
    with pytest.raises(InvalidLevelDB):
        snappy_decompress(compressed)


@pytest.mark.parametrize('compression', [0, 1])
def test_read_leveldb_table_and_log(chrome_user_data: FakeChromeUserData, compression: int) -> None:
    path = chrome_user_data.write_leveldb('Default',
                                          'db', [(b'a', b'1'), (b'b', b'2'), (b'c', b'3')],
                                          [(b'b', b'20'), (b'c', None), (b'd', b'4')],
                                          compression=compression)
    assert is_leveldb(path)
    records = list(read_leveldb(path))
    assert [(r.key, r.value) for r in records] == [(b'a', b'1'), (b'b', b'20'), (b'd', b'4')]
    assert [r.sequence for r in records] == [1, 4, 6]


def test_read_leveldb_ignores_stale_files(chrome_user_data: FakeChromeUserData) -> None:
    path = chrome_user_data.write_leveldb('Default', 'db', [(b'a', b'1')])
    (path / '000001.log').write_bytes(_record(1, _batch(99, (b'stale', b'x'))))
    (path / 'notes.txt').write_text('', encoding='utf-8')
    assert [r.key for r in read_leveldb(path)] == [b'a']


def test_read_leveldb_without_manifest(tmp_path: Path) -> None:
    (tmp_path / '000001.log').write_bytes(_record(1, _batch(1, (b'k', b'v'))))
    assert not is_leveldb(tmp_path)
    assert [(r.key, r.value) for r in read_leveldb(tmp_path)] == [(b'k', b'v')]


def test_read_leveldb_unknown_manifest_tag(chrome_user_data: FakeChromeUserData) -> None:
    path = chrome_user_data.write_leveldb('Default', 'db', [(b'a', b'1')])
    (path / 'MANIFEST-000001').write_bytes(_record(1, b'\x7f'))
    (path / '000009.log').write_bytes(_record(1, _batch(50, (b'z', b'9'))))
    assert [r.key for r in read_leveldb(path)] == [b'a', b'z']


def test_read_leveldb_manifest_deleted_file(chrome_user_data: FakeChromeUserData) -> None:
    path = chrome_user_data.write_leveldb('Default', 'db', [(b'a', b'1')], [(b'b', b'2')])
    edit = b'\x03\x05\x04\x09\x09\x00\x05\x00\x02ab\x06\x00\x02'
    (path / 'MANIFEST-000001').write_bytes((path / 'MANIFEST-000001').read_bytes() +
                                           _record(1, edit))
    assert [r.key for r in read_leveldb(path)] == [b'b']


def test_read_leveldb_older_write_in_newer_file(chrome_user_data: FakeChromeUserData) -> None:
    path = chrome_user_data.write_leveldb('Default', 'db', [(b'a', b'1')])
    (path / '000004.log').write_bytes(_record(1, _batch(0, (b'a', b'old'))))
    assert [r.value for r in read_leveldb(path)] == [b'1']


def test_read_leveldb_zstd(chrome_user_data: FakeChromeUserData, mocker: MockerFixture) -> None:
    zstd = mocker.MagicMock()
    zstd.decompress.side_effect = lambda block: block
    mocker.patch.dict('sys.modules', {
        'compression': mocker.MagicMock(zstd=zstd),
        'compression.zstd': zstd
    })
    path = chrome_user_data.write_leveldb('Default', 'db', [(b'a', b'1')])
    data = bytearray((path / '000002.ldb').read_bytes())
    data[21] = 2
    (path / '000002.ldb').write_bytes(bytes(data))
    assert [r.key for r in read_leveldb(path)] == [b'a']


def test_read_leveldb_truncated_slice(tmp_path: Path) -> None:
    batch = (1).to_bytes(8, 'little') + (1).to_bytes(4, 'little') + b'\x01\x09k'
    (tmp_path / '000001.log').write_bytes(_record(1, batch))
    assert list(read_leveldb(tmp_path)) == []


def test_read_leveldb_bad_block_handle(chrome_user_data: FakeChromeUserData) -> None:
    path = chrome_user_data.write_leveldb('Default', 'db', [(b'a', b'1')])
    data = bytearray((path / '000002.ldb').read_bytes())
    # The index block's single entry is a 9-byte key followed by the data block handle.
    handle = data.index(b'\x00\x15', 26)
    data[handle + 1] = 0x7F
    (path / '000002.ldb').write_bytes(bytes(data))
    assert list(read_leveldb(path)) == []


def test_read_leveldb_short_block(chrome_user_data: FakeChromeUserData) -> None:
    path = chrome_user_data.write_leveldb('Default', 'db', [(b'a', b'1')])
    data = bytearray((path / '000002.ldb').read_bytes())
    data[data.index(b'\x00\x15', 26) + 1] = 0
    (path / '000002.ldb').write_bytes(bytes(data))
    assert list(read_leveldb(path)) == []


def test_read_leveldb_short_internal_key(chrome_user_data: FakeChromeUserData) -> None:
    path = chrome_user_data.write_leveldb('Default', 'db', [(b'a', b'1')])
    data = bytearray((path / '000002.ldb').read_bytes())
    data[1] = 3
    (path / '000002.ldb').write_bytes(bytes(data))
    assert list(read_leveldb(path)) == []


def test_read_leveldb_fragmented_log(tmp_path: Path) -> None:
    payload = _batch(1, (b'key', b'v' * 100))
    log = (_record(2, payload[:10]) + _record(3, payload[10:20]) + _record(4, payload[20:]) +
           _record(3, b'orphan') + _record(4, b'orphan') + _record(0, b''))
    (tmp_path / '000001.log').write_bytes(log)
    assert [(r.key, r.value) for r in read_leveldb(tmp_path)] == [(b'key', b'v' * 100)]


def test_read_leveldb_log_block_padding(tmp_path: Path) -> None:
    first = _batch(1, (b'a', b'1'))
    filler = 32768 - 3 - 7 - len(first) - 7
    log = (_record(1, first) + _record(0, b'\x00' * filler) + b'\x00' * 3 +
           _record(1, _batch(3, (b'b', b'2'))))
    (tmp_path / '000001.log').write_bytes(log)
    assert [r.key for r in read_leveldb(tmp_path)] == [b'a', b'b']


def test_read_leveldb_truncated_log(tmp_path: Path) -> None:
    (tmp_path / '000001.log'
     ).write_bytes(_record(1, _batch(1, (b'a', b'1'))) + b'\x00\x00\x00\x00\xff\x00\x01')
    assert [r.key for r in read_leveldb(tmp_path)] == [b'a']


def test_read_leveldb_malformed_batch(tmp_path: Path) -> None:
    (tmp_path / '000001.log'
     ).write_bytes(_record(1, b'\x00' * 11) + _record(1,
                                                      _batch(1, (b'a', b'1'))[:-1] + b'\x05'))
    assert list(read_leveldb(tmp_path)) == []


def test_read_leveldb_batch_count_exceeds_records(tmp_path: Path) -> None:
    batch = bytearray(_batch(1, (b'a', b'1')))
    batch[8] = 2
    (tmp_path / '000001.log').write_bytes(_record(1, bytes(batch)))
    assert [r.key for r in read_leveldb(tmp_path)] == [b'a']


def test_read_leveldb_unknown_batch_type(tmp_path: Path) -> None:
    batch = (1).to_bytes(8, 'little') + (1).to_bytes(4, 'little') + b'\x07\x01k'
    (tmp_path / '000001.log').write_bytes(_record(1, batch))
    assert list(read_leveldb(tmp_path)) == []


def test_read_leveldb_bad_table(chrome_user_data: FakeChromeUserData) -> None:
    path = chrome_user_data.write_leveldb('Default', 'db', [(b'a', b'1')], [(b'b', b'2')])
    (path / '000002.ldb').write_bytes(b'\x00' * 60)
    assert [r.key for r in read_leveldb(path)] == [b'b']


@pytest.mark.parametrize('compression', [2, 9])
def test_read_leveldb_unsupported_compression(chrome_user_data: FakeChromeUserData,
                                              mocker: MockerFixture, compression: int) -> None:
    mocker.patch.dict('sys.modules', {'compression': None, 'compression.zstd': None})
    path = chrome_user_data.write_leveldb('Default', 'db', [(b'a', b'1')])
    data = bytearray((path / '000002.ldb').read_bytes())
    # One entry (3 length bytes, a 9-byte internal key, and a 1-byte value) plus the restart
    # array puts the block trailer's compression byte at offset 21.
    data[21] = compression
    (path / '000002.ldb').write_bytes(bytes(data))
    assert list(read_leveldb(path)) == []


def test_read_leveldb_removed_file(chrome_user_data: FakeChromeUserData,
                                   mocker: MockerFixture) -> None:
    path = chrome_user_data.write_leveldb('Default', 'db', [(b'a', b'1')], [(b'b', b'2')])
    original = type(path).read_bytes

    def read_bytes(self: Path) -> bytes:
        if self.suffix == '.ldb':
            raise FileNotFoundError
        return original(self)

    mocker.patch('pathlib.Path.read_bytes', read_bytes)
    assert [r.key for r in read_leveldb(path)] == [b'b']


def test_read_leveldb_not_a_directory(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        list(read_leveldb(tmp_path / 'missing'))
