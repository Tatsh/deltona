"""Tests for the Chrome web storage commands and library functions."""

from __future__ import annotations

from typing import TYPE_CHECKING
import errno
import json

import pytest

from deltona.chrome.storage import (
    decode_bytes,
    leveldb_databases,
    read_extension_storage,
    read_indexeddb,
    read_leveldb_records,
    read_local_storage,
    read_local_storage_metadata,
    read_session_storage,
)
from deltona.commands.chrome import chrome_dump

if TYPE_CHECKING:
    from pathlib import Path
    import os

    from click.testing import CliRunner
    from pytest_mock import MockerFixture

    from .conftest import FakeChromeUserData

_IDB_DIRECTORY = 'IndexedDB/https_example.com_0.indexeddb.leveldb'


def _idb_string(text: str) -> bytes:
    return bytes((len(text),)) + text.encode('utf-16-be')


def _write_local_storage(chrome_user_data: FakeChromeUserData) -> None:
    chrome_user_data.write_leveldb('Default', 'Local Storage/leveldb', [
        (b'VERSION', b'1'),
        (b'META:https://example.com', b'\x08\x80\x80\x80\x80\x80\x80\xe0\x17\x10\x2a'),
        (b'METAACCESS:https://example.com', b'\x08\x80\x80\x80\x80\x80\x80\xe0\x17'),
        (b'METAACCESS:https://other.example', b'\x08\x80\x80\x80\x80\x80\x80\xe0\x17'),
        (b'META:https://broken.example', b'\x08\xff'),
        (b'META:https://typed.example', b'\x0a\x01x'),
        (b'_https://example.com\x00\x01latin', b'\x01caf\xe9'),
        (b'_https://example.com\x00\x00w\x00i\x00d\x00e\x00', b'\x00h\x00i\x00'),
        (b'_https://example.com\x00\x01bad', b'\x02x'),
        (b'_no-separator', b'\x01x'),
    ])


def _write_session_storage(chrome_user_data: FakeChromeUserData) -> None:
    chrome_user_data.write_leveldb('Default', 'Session Storage', [
        (b'version', b'1'),
        (b'next-map-id', b'4'),
        (b'namespace-aaa_1-https://example.com/', b'1'),
        (b'namespace-bbb_2-https://example.com/', b'1'),
        (b'namespace-ccc_3-https://other.example/', b'not a number'),
        (b'namespace-', b''),
        (b'map-1-', b'2'),
        (b'map-1-key', 'value'.encode('utf-16-le')),
        (b'map-3-orphan', 'lost'.encode('utf-16-le')),
        (b'map-x-bad', b''),
        (b'map-', b''),
    ])


def _write_extension_storage(chrome_user_data: FakeChromeUserData) -> None:
    chrome_user_data.write_leveldb('Default', 'Local Extension Settings/extone',
                                   [(b'settings', b'{"theme": "dark"}'), (b'raw', b'not json')])
    chrome_user_data.write_leveldb('Default', 'Local Extension Settings/exttwo', [(b'count', b'3')])
    chrome_user_data.write_text('Default', 'Local Extension Settings/notadb/file', '')


def _write_indexeddb(chrome_user_data: FakeChromeUserData) -> None:
    chrome_user_data.write_leveldb('Default', _IDB_DIRECTORY, [
        (b'\x00\x00\x00\x00\x00', b'\x01'),
        (b'\x00\x00\x00\x00\xc9' + _idb_string('https://example.com') + _idb_string('db'), b'\x01'),
        (b'\x00\x00\x00\x00\xc9' + _idb_string('https://example.com') + _idb_string('empty'),
         b'\x02'),
        (b'\x00\x01\x00\x00\xc8' + _idb_string('store'), b'\x01'),
        (b'\x00\x01\x00\x00\x00', b'\x00'),
        (b'\x00\x01\x00\x00', b''),
        (b'\x00\x01\x01\x01\x01a', b'value'),
        (b'\x00\x01\x01\x01\x01b', b'value'),
        (b'\x00\x01\x01\x1e\x01a', b'index'),
        (b'\x00\x00\x00\x00\xc9\x05', b'\x01'),
        (b'\xe0\x01', b''),
    ], [(b'', b'')])


@pytest.mark.parametrize(('data', 'expected'), [(b'text\n', 'text\n'), (b'\xff', b'\xff'),
                                                (b'a\x00b', b'a\x00b')])
def test_decode_bytes(data: bytes, expected: str | bytes) -> None:
    assert decode_bytes(data) == expected


def test_read_local_storage(chrome_user_data: FakeChromeUserData) -> None:
    profile = chrome_user_data.add_profile()
    _write_local_storage(chrome_user_data)
    assert list(read_local_storage(profile)) == [{
        'storage_key': 'https://example.com',
        'key': 'wide',
        'value': 'hi',
        'encoding': 'utf-16-le'
    }, {
        'storage_key': 'https://example.com',
        'key': 'latin',
        'value': 'café',
        'encoding': 'latin-1'
    }]


def test_read_local_storage_metadata(chrome_user_data: FakeChromeUserData) -> None:
    profile = chrome_user_data.add_profile()
    _write_local_storage(chrome_user_data)
    records = read_local_storage_metadata(profile)
    assert [r['storage_key'] for r in records] == [
        'https://example.com', 'https://other.example', 'https://typed.example'
    ]
    assert records[0]['size'] == 42
    assert records[0]['last_modified'] is not None
    assert records[0]['last_accessed'] == records[0]['last_modified']
    assert records[1]['last_modified'] is None
    assert records[2]['size'] is None


def test_read_local_storage_missing(chrome_user_data: FakeChromeUserData) -> None:
    profile = chrome_user_data.add_profile()
    with pytest.raises(FileNotFoundError):
        list(read_local_storage(profile))
    with pytest.raises(FileNotFoundError):
        read_local_storage_metadata(profile)


def test_read_session_storage(chrome_user_data: FakeChromeUserData) -> None:
    profile = chrome_user_data.add_profile()
    _write_session_storage(chrome_user_data)
    assert read_session_storage(profile) == [{
        'namespace': 'aaa_1',
        'storage_key': 'https://example.com/',
        'map_id': 1,
        'key': 'key',
        'value': 'value'
    }, {
        'namespace': 'bbb_2',
        'storage_key': 'https://example.com/',
        'map_id': 1,
        'key': 'key',
        'value': 'value'
    }, {
        'namespace': None,
        'storage_key': None,
        'map_id': 3,
        'key': 'orphan',
        'value': 'lost'
    }]


def test_read_extension_storage(chrome_user_data: FakeChromeUserData) -> None:
    profile = chrome_user_data.add_profile()
    _write_extension_storage(chrome_user_data)
    assert list(read_extension_storage(profile)) == [{
        'extension_id': 'extone',
        'key': 'raw',
        'value': 'not json'
    }, {
        'extension_id': 'extone',
        'key': 'settings',
        'value': {
            'theme': 'dark'
        }
    }, {
        'extension_id': 'exttwo',
        'key': 'count',
        'value': 3
    }]
    assert [r['key'] for r in read_extension_storage(profile, 'local', 'exttwo')] == ['count']
    assert list(read_extension_storage(profile, 'sync')) == []


def test_read_indexeddb(chrome_user_data: FakeChromeUserData) -> None:
    profile = chrome_user_data.add_profile()
    assert read_indexeddb(profile) == []
    _write_indexeddb(chrome_user_data)
    assert read_indexeddb(profile) == [{
        'directory': 'https_example.com_0.indexeddb.leveldb',
        'id': 1,
        'name': 'db',
        'origin': 'https://example.com',
        'object_stores': [{
            'id': 1,
            'name': 'store',
            'record_count': 2
        }]
    }, {
        'directory': 'https_example.com_0.indexeddb.leveldb',
        'id': 2,
        'name': 'empty',
        'origin': 'https://example.com',
        'object_stores': []
    }]


def test_leveldb_databases(chrome_user_data: FakeChromeUserData) -> None:
    profile = chrome_user_data.add_profile()
    _write_session_storage(chrome_user_data)
    chrome_user_data.write_text('Default', 'Other/CURRENT', '')
    assert [r['path'] for r in leveldb_databases(profile)] == ['Session Storage']


def test_leveldb_databases_removed_file(chrome_user_data: FakeChromeUserData,
                                        mocker: MockerFixture) -> None:
    profile = chrome_user_data.add_profile()
    _write_session_storage(chrome_user_data)
    database = profile / 'Session Storage'
    expected = sum(f.stat().st_size for f in database.iterdir())
    (database / 'gone.ldb').write_bytes(b'x' * 10)
    (database / 'subdirectory').mkdir()
    original = type(database).stat

    def stat(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if self.name == 'gone.ldb':
            raise FileNotFoundError
        return original(self, follow_symlinks=follow_symlinks)

    mocker.patch('pathlib.Path.stat', stat)
    assert [r['size'] for r in leveldb_databases(profile)] == [expected]


def test_read_leveldb_records(chrome_user_data: FakeChromeUserData) -> None:
    profile = chrome_user_data.add_profile()
    _write_session_storage(chrome_user_data)
    records = list(read_leveldb_records(profile / 'Session Storage'))
    assert records[0] == {'key': 'map-', 'value': '', 'sequence': 11}
    assert {'key': 'map-1-key', 'value': b'v\x00a\x00l\x00u\x00e\x00', 'sequence': 8} in records
    with pytest.raises(FileNotFoundError) as exc_info:
        list(read_leveldb_records(profile / 'missing'))
    assert exc_info.value.errno == errno.ENOENT
    assert exc_info.value.filename == str(profile / 'missing')


def test_list_local_storage(runner: CliRunner, chrome_user_data: FakeChromeUserData) -> None:
    chrome_user_data.add_profile()
    _write_local_storage(chrome_user_data)
    result = runner.invoke(chrome_dump,
                           [*chrome_user_data.argv, 'list-local-storage', '-j', '-o', 'example'])
    assert result.exit_code == 0
    assert [r['key'] for r in json.loads(result.output)] == ['wide', 'latin']
    result = runner.invoke(chrome_dump, [*chrome_user_data.argv, 'list-local-storage', '-m'])
    assert result.exit_code == 0
    assert 'other.example' in result.output


def test_list_local_storage_markup_in_value(runner: CliRunner, chrome_user_data: FakeChromeUserData,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('COLUMNS', '1000')
    chrome_user_data.add_profile()
    value = r'[/^example\.co$/, /^example\.com$/]'
    chrome_user_data.write_leveldb(
        'Default', 'Local Storage/leveldb',
        [(b'_https://[/b].example\x00\x01key', b'\x01' + value.encode())])
    result = runner.invoke(chrome_dump, [*chrome_user_data.argv, 'list-local-storage'])
    assert result.exit_code == 0, result.output
    assert value in result.output
    assert 'https://[/b].example' in result.output


def test_list_local_storage_missing(runner: CliRunner,
                                    chrome_user_data: FakeChromeUserData) -> None:
    chrome_user_data.add_profile()
    result = runner.invoke(chrome_dump, [*chrome_user_data.argv, 'list-local-storage'])
    assert result.exit_code == 1
    assert 'No Local Storage database' in result.output


def test_list_session_storage(runner: CliRunner, chrome_user_data: FakeChromeUserData) -> None:
    chrome_user_data.add_profile()
    _write_session_storage(chrome_user_data)
    result = runner.invoke(chrome_dump,
                           [*chrome_user_data.argv, 'list-session-storage', '-j', '-o', 'example'])
    assert result.exit_code == 0
    assert [r['namespace'] for r in json.loads(result.output)] == ['aaa_1', 'bbb_2']
    result = runner.invoke(chrome_dump, [*chrome_user_data.argv, 'list-session-storage'])
    assert result.exit_code == 0
    assert 'orphan' in result.output


def test_list_session_storage_missing(runner: CliRunner,
                                      chrome_user_data: FakeChromeUserData) -> None:
    chrome_user_data.add_profile()
    result = runner.invoke(chrome_dump, [*chrome_user_data.argv, 'list-session-storage'])
    assert result.exit_code == 1
    assert 'No Session Storage database' in result.output


def test_list_extension_storage(runner: CliRunner, chrome_user_data: FakeChromeUserData) -> None:
    chrome_user_data.add_profile()
    _write_extension_storage(chrome_user_data)
    result = runner.invoke(chrome_dump,
                           [*chrome_user_data.argv, 'list-extension-storage', '-j', '-i', 'extone'])
    assert result.exit_code == 0
    assert [r['key'] for r in json.loads(result.output)] == ['raw', 'settings']


def test_list_indexeddb(runner: CliRunner, chrome_user_data: FakeChromeUserData) -> None:
    chrome_user_data.add_profile()
    _write_indexeddb(chrome_user_data)
    result = runner.invoke(chrome_dump, [*chrome_user_data.argv, 'list-indexeddb', '-j'])
    assert result.exit_code == 0
    assert [r['name'] for r in json.loads(result.output)] == ['db', 'empty']
    result = runner.invoke(chrome_dump, [*chrome_user_data.argv, 'list-indexeddb'])
    assert result.exit_code == 0
    assert 'store' in result.output
    assert 'empty' in result.output


def test_list_leveldb(runner: CliRunner, chrome_user_data: FakeChromeUserData) -> None:
    chrome_user_data.add_profile()
    _write_session_storage(chrome_user_data)
    result = runner.invoke(chrome_dump, [*chrome_user_data.argv, 'list-leveldb', '-j'])
    assert result.exit_code == 0
    assert [r['path'] for r in json.loads(result.output)] == ['Session Storage']


def test_dump_leveldb(runner: CliRunner, chrome_user_data: FakeChromeUserData) -> None:
    profile = chrome_user_data.add_profile()
    _write_session_storage(chrome_user_data)
    result = runner.invoke(
        chrome_dump,
        [*chrome_user_data.argv, 'dump-leveldb', 'Session Storage', '-j', '-k', 'namespace-a'])
    assert result.exit_code == 0
    assert [r['key'] for r in json.loads(result.output)] == ['namespace-aaa_1-https://example.com/']
    result = runner.invoke(
        chrome_dump,
        [*chrome_user_data.argv, 'dump-leveldb',
         str(profile / 'Session Storage'), '-k', 'map-1-k'])
    assert result.exit_code == 0
    assert '760061006c0075006500' in result.output
    result = runner.invoke(chrome_dump, [*chrome_user_data.argv, 'dump-leveldb', 'missing'])
    assert result.exit_code == 1
    assert 'is not a LevelDB database' in result.output
