"""Configuration for Pytest."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NoReturn
from urllib.parse import parse_qs, urlsplit
import json
import os
import re
import sqlite3

from click.testing import CliRunner
import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path
    from typing import Self

    from pytest_mock import MockerFixture

if os.getenv('_PYTEST_RAISE', '0') != '0':  # pragma no cover

    @pytest.hookimpl(tryfirst=True)
    def pytest_exception_interact(call: pytest.CallInfo[None]) -> NoReturn:
        assert call.excinfo is not None
        raise call.excinfo.value

    @pytest.hookimpl(tryfirst=True)
    def pytest_internalerror(excinfo: pytest.ExceptionInfo[BaseException]) -> NoReturn:
        raise excinfo.value


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def raw_body() -> Callable[[str], dict[str, str]]:
    return lambda text: {RAW_BODY_KEY: text}


@pytest.fixture
def fake_sysfs(tmp_path: Path) -> tuple[Path, Path]:
    """
    Fake ``/sys/block`` and udev database.

    ``sda`` is an ATA disk with a LUKS partition, ``sdb`` a USB reader with no medium and no udev
    record, and ``sdc`` a disk with only a plain udev model and a broken device-mapper holder.
    """
    devices = tmp_path / 'sys' / 'devices'
    sys_block = tmp_path / 'sys' / 'block'
    udev_data = tmp_path / 'run' / 'udev' / 'data'
    sys_block.mkdir(parents=True)
    udev_data.mkdir(parents=True)
    (devices / 'virtual' / 'block' / 'dm-0' / 'dm').mkdir(parents=True)
    (devices / 'virtual' / 'block' / 'dm-0' / 'dm' / 'name').write_text('root\n')
    (devices / 'virtual' / 'block' / 'dm-1').mkdir(parents=True)
    for name, parent, dev, size in (
        ('sda', 'pci0000:00/0000:00:17.0/ata1/host0/target0:0:0/0:0:0:0', '8:0', '1953525168\n'),
        ('sdb', 'pci0000:00/0000:00:14.0/usb1/1-1/host6/target6:0:0/6:0:0:0', '8:16', '0\n'),
        ('sdc', 'pci0000:00/0000:00:17.0/ata2/host1/target1:0:0/1:0:0:0', '8:32', None),
    ):
        block = devices / parent / 'block' / name
        block.mkdir(parents=True)
        (block / 'dev').write_text(f'{dev}\n')
        if size is not None:
            (block / 'size').write_text(size)
        (sys_block / name).symlink_to(block)
    (sys_block / 'sda' / 'sda1' / 'holders').mkdir(parents=True)
    (sys_block / 'sda' / 'sda1' / 'holders' / 'dm-0').symlink_to(
        devices / 'virtual' / 'block' / 'dm-0')
    (sys_block / 'sdc' / 'holders').mkdir()
    (sys_block / 'sdc' / 'holders' / 'dm-1').symlink_to(devices / 'virtual' / 'block' / 'dm-1')
    (udev_data / 'b8:0').write_text(
        'S:disk/by-id/ata-x\n'
        'E:ID_MODEL=Samsung_SSD_860_EVO_1TB\n'
        'E:ID_MODEL_ENC=Samsung\\x20SSD\\x20860\\x20EVO\\x201TB\\x20\\x20\n'
        'E:ID_SERIAL_SHORT=S3Z9NB0K123456X\n')
    (udev_data / 'b8:32').write_text('E:ID_MODEL=WDC_WD40EFRX\n')
    return sys_block, udev_data


class FakeChromeUserData:
    """Builds a Chrome user data directory on disk for :py:mod:`deltona.chrome` tests."""
    def __init__(self, root: Path) -> None:
        self.config_path = root / 'config'
        self.cache_path = root / 'cache'
        self.config_path.mkdir(parents=True)
        self.cache_path.mkdir(parents=True)
        self.local_state: dict[str, Any] = {'browser': {}, 'profile': {'info_cache': {}}}
        self.write_local_state()

    @property
    def argv(self) -> list[str]:
        """Arguments selecting this directory, for use with the ``chrome-dump`` group."""
        return ['-c', str(self.config_path), '-C', str(self.cache_path)]

    def add_profile(self, directory: str = 'Default', **info: Any) -> Path:
        """Create a profile directory, register it in ``Local State``, and return its path."""
        path = self.config_path / directory
        path.mkdir(parents=True, exist_ok=True)
        (self.cache_path / directory).mkdir(parents=True, exist_ok=True)
        if not (path / 'Preferences').is_file():
            self.write_json(directory, 'Preferences', {})
        self.local_state['profile']['info_cache'][directory] = info
        self.write_local_state()
        return path

    def write_local_state(self) -> None:
        """Write the current ``Local State`` contents."""
        (self.config_path / 'Local State').write_text(json.dumps(self.local_state),
                                                      encoding='utf-8')

    def write_version(self, version: str = '152.0.7977.42') -> None:
        """Write the ``Last Version`` file."""
        (self.config_path / 'Last Version').write_text(version, encoding='utf-8')

    def write_json(self, directory: str, name: str, data: Any) -> Path:
        """Write a JSON file into a profile directory and return its path."""
        path = self.config_path / directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding='utf-8')
        return path

    def write_text(self, directory: str, name: str, text: str) -> Path:
        """Write a text file into a profile directory and return its path."""
        path = self.config_path / directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def write_database(self,
                       directory: str,
                       name: str,
                       schema: Sequence[str],
                       rows: Mapping[str, Sequence[Sequence[Any]]] | None = None,
                       meta: Mapping[str, Any] | None = None) -> Path:
        """
        Create a SQLite database inside a profile directory.

        ``schema`` holds ``CREATE`` statements, ``rows`` maps a table name to the rows to insert,
        and ``meta`` populates a ``meta`` table when given.
        """
        path = self.config_path / directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path)
        try:
            for statement in schema:
                connection.execute(statement)
            if meta is not None:
                connection.execute('CREATE TABLE meta(key LONGVARCHAR NOT NULL UNIQUE PRIMARY KEY,'
                                   ' value LONGVARCHAR)')
                connection.executemany('INSERT INTO meta VALUES (?, ?)', list(meta.items()))
            for table, values in (rows or {}).items():
                for row in values:
                    placeholders = ', '.join('?' * len(row))
                    statement = f'INSERT INTO {table} VALUES ({placeholders})'  # ruff: ignore[suspicious-sql-string-construction]
                    connection.execute(statement, row)
            connection.commit()
        finally:
            connection.close()
        return path

    def write_leveldb(self,
                      directory: str,
                      name: str,
                      table: Sequence[tuple[bytes, bytes | None]] = (),
                      log: Sequence[tuple[bytes, bytes | None]] = (),
                      *,
                      compression: int = 0) -> Path:
        """
        Create a LevelDB database inside a profile directory and return its path.

        ``table`` records go into sorted table ``000002.ldb`` with sequence numbers starting at 1,
        and ``log`` records go into one write batch in ``000003.log`` after them. A ``None`` value
        writes a deletion. ``compression`` is ``0`` for none or ``1`` for Snappy.
        """
        path = self.config_path / directory / name
        path.mkdir(parents=True, exist_ok=True)
        entries = sorted(
            (key, sequence, value) for sequence, (key, value) in enumerate(table, start=1))
        internal = [(key + ((sequence << 8) | (value is not None)).to_bytes(8, 'little'), value
                     or b'') for key, sequence, value in entries]
        table_bytes = _leveldb_table(internal, compression)
        (path / '000002.ldb').write_bytes(table_bytes)
        batch = bytearray((len(table) + 1).to_bytes(8, 'little') + len(log).to_bytes(4, 'little'))
        for key, value in log:
            batch += bytes((value is not None,)) + _varint(len(key)) + key
            if value is not None:
                batch += _varint(len(value)) + value
        (path / '000003.log').write_bytes(_leveldb_log_record(bytes(batch)))
        smallest = internal[0][0] if internal else b''
        largest = internal[-1][0] if internal else b''
        edit = (b'\x01' + _varint(len(b'leveldb.BytewiseComparator')) +
                b'leveldb.BytewiseComparator' + b'\x02\x03' + b'\x07\x00\x02' +
                _varint(len(table_bytes)) + _varint(len(smallest)) + smallest +
                _varint(len(largest)) + largest)
        (path / 'MANIFEST-000001').write_bytes(_leveldb_log_record(edit))
        (path / 'CURRENT').write_text('MANIFEST-000001\n', encoding='utf-8')
        return path


def _varint(value: int) -> bytes:
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _leveldb_log_record(payload: bytes) -> bytes:
    return b'\x00' * 4 + len(payload).to_bytes(2, 'little') + b'\x01' + payload


def _leveldb_block(entries: Sequence[tuple[bytes, bytes]]) -> bytes:
    out = bytearray()
    for key, value in entries:
        out += b'\x00' + _varint(len(key)) + _varint(len(value)) + key + value
    return bytes(out + (0).to_bytes(4, 'little') + (1).to_bytes(4, 'little'))


def _leveldb_table(entries: Sequence[tuple[bytes, bytes]], compression: int) -> bytes:
    data = _leveldb_block(entries)
    if compression:
        # The block is encoded as a Snappy stream of literals, each at most 60 bytes long.
        chunks = [data[i:i + 60] for i in range(0, len(data), 60)]
        data = _varint(len(data)) + b''.join(bytes(((len(c) - 1) << 2,)) + c for c in chunks)
    out = bytearray(data + bytes((compression,)) + b'\x00' * 4)
    last_key = entries[-1][0] if entries else b''
    index = _leveldb_block([(last_key, _varint(0) + _varint(len(data)))])
    index_offset = len(out)
    out += index + b'\x00' * 5
    meta_offset = len(out)
    out += _leveldb_block([]) + b'\x00' * 5
    handles = (_varint(meta_offset) + _varint(len(_leveldb_block([]))) + _varint(index_offset) +
               _varint(len(index)))
    out += handles.ljust(40, b'\x00') + (0xDB4775248B80FB57).to_bytes(8, 'little')
    return bytes(out)


@pytest.fixture
def chrome_user_data(tmp_path: Path) -> FakeChromeUserData:
    return FakeChromeUserData(tmp_path)


@dataclass
class FakePull:
    number: int
    user_login: str = 'dependabot[bot]'
    merged: bool = True
    merge_error: int | None = None
    get_error: int | None = None
    close_error: int | None = None
    comments: list[str] = field(default_factory=list)


@dataclass
class FakeRepo:
    full_name: str
    archived: bool = False
    security_status: str | None = None
    default_branch: str = 'main'
    files: set[str] = field(default_factory=set)
    contents_exc: dict[str, BaseException] = field(default_factory=dict)
    pulls: list[FakePull] = field(default_factory=list)
    pulls_error: int | None = None

    @property
    def name(self) -> str:
        return self.full_name.split('/')[-1]

    def payload(self, *, full: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            'archived': self.archived,
            'default_branch': self.default_branch,
            'full_name': self.full_name,
            'name': self.name,
        }
        # Mirror GitHub: security_and_analysis is only returned by the single-repository
        # endpoint, never by the /user/repos list endpoint.
        if full and self.security_status is not None:
            data['security_and_analysis'] = {
                'dependabot_security_updates': {
                    'status': self.security_status
                }
            }
        return data


RAW_BODY_KEY = '__raw_body__'
"""Payloads carrying this key are sent verbatim, so that ``json()`` raises as niquests would.

A key rather than a marker class, because pytest imports this file as a top level ``conftest``
module while tests refer to it as ``tests.conftest``, and the two copies of any class defined
here would fail ``isinstance`` against each other.
"""


class _FakeResponse:
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        self.headers = {'content-type': 'application/json; charset=utf-8'}
        self._raw = isinstance(payload, dict) and RAW_BODY_KEY in payload
        if self._raw:
            self.content = str(payload[RAW_BODY_KEY]).encode()
        else:
            self.content = b'' if payload is None else json.dumps(payload).encode()
        self._payload = payload

    @property
    def ok(self) -> bool:
        return self.status_code < 400

    @property
    def text(self) -> str:
        return self.content.decode()

    def json(self) -> Any:
        if self._raw:
            return json.loads(self.content)
        return self._payload


class FakeGmail:
    """In-memory Gmail API used to drive :py:mod:`deltona.gmail` through niquests."""

    _MODIFY = re.compile(r'/users/me/threads/(?P<id>[^/]+)/modify$')

    def __init__(self) -> None:
        self.access_token = 'fake_access_token'
        self.token_status = 200
        self.token_payload: Any = None
        self.search_status = 200
        self.modify_status = 200
        self.thread_ids: list[str] = []
        self.thread_ids_by_query: dict[str, list[str]] | None = None
        self.queries: list[str] = []
        self.archived_threads: list[str] = []
        self.modify_bodies: list[Mapping[str, Any]] = []
        self.token_requests: list[Mapping[str, str]] = []

    def route(self, method: str, url: str, params: Mapping[str, str] | None,
              data: Mapping[str, str] | None) -> tuple[int, Any]:
        if url.startswith('https://oauth2.googleapis.com/token'):
            self.token_requests.append(dict(data or {}))
            if self.token_payload is not None:
                return self.token_status, self.token_payload
            return self.token_status, {'access_token': self.access_token}
        if (match := self._MODIFY.search(url)):
            if self.modify_status >= 400:
                return self.modify_status, {'error': {'message': 'modify failed'}}
            self.archived_threads.append(match['id'])
            self.modify_bodies.append(dict(data or {}))
            return self.modify_status, {'id': match['id']}
        if url.endswith('/users/me/threads'):
            query = (params or {}).get('q', '')
            self.queries.append(query)
            if self.search_status >= 400:
                return self.search_status, {'error': {'message': 'search failed'}}
            thread_ids = (self.thread_ids if self.thread_ids_by_query is None else
                          self.thread_ids_by_query.get(query, []))
            return 200, {'threads': [{'id': thread_id} for thread_id in thread_ids]}
        msg = f'Unhandled Gmail route: {method} {url}'
        raise AssertionError(msg)


class _FakeAsyncSession:
    def __init__(self, fake: FakeGitHub) -> None:
        self._fake = fake

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    async def request(self,
                      method: str,
                      url: str,
                      *,
                      headers: Mapping[str, str] | None = None,
                      data: bytes | None = None) -> _FakeResponse:
        status, payload = self._fake.route(method, url, data)
        return _FakeResponse(status, payload)

    async def get(self,
                  url: str,
                  *,
                  headers: Mapping[str, str] | None = None,
                  params: Mapping[str, str] | None = None) -> _FakeResponse:
        # Job logs are plain text rather than JSON, so they do not go through gidgethub and land
        # here instead of in route().
        if (log := self._fake.job_log_route(url)) is not None:
            status, text = log
            return _FakeResponse(status, {RAW_BODY_KEY: text})
        status, payload = self._fake.gmail.route('GET', url, params, None)
        return _FakeResponse(status, payload)

    async def post(self,
                   url: str,
                   *,
                   headers: Mapping[str, str] | None = None,
                   data: Mapping[str, str] | None = None,
                   json: Mapping[str, Any] | None = None) -> _FakeResponse:
        status, payload = self._fake.gmail.route('POST', url, None, data if json is None else json)
        return _FakeResponse(status, payload)


class FakeGitHub:
    """In-memory GitHub API used to drive :py:mod:`deltona.git` through niquests."""

    _MERGE = re.compile(r'^/repos/(?P<full>[^/]+/[^/]+)/pulls/(?P<num>\d+)/merge$')
    _PULL = re.compile(r'^/repos/(?P<full>[^/]+/[^/]+)/pulls/(?P<num>\d+)$')
    _PULLS = re.compile(r'^/repos/(?P<full>[^/]+/[^/]+)/pulls$')
    _CONTENTS = re.compile(r'^/repos/(?P<full>[^/]+/[^/]+)/contents/(?P<path>.+)$')
    _COMMENTS = re.compile(r'^/repos/(?P<full>[^/]+/[^/]+)/issues/(?P<num>\d+)/comments$')
    _REPO = re.compile(r'^/repos/(?P<full>[^/]+/[^/]+)$')
    _THREAD = re.compile(r'^/notifications/threads/(?P<id>[^/]+)$')
    _RUNS = re.compile(r'^/repos/(?P<full>[^/]+/[^/]+)/actions/runs$')
    _RUN_JOBS = re.compile(r'^/repos/(?P<full>[^/]+/[^/]+)/actions/runs/(?P<run>\d+)/jobs$')
    _RERUN = re.compile(
        r'^/repos/(?P<full>[^/]+/[^/]+)/actions/runs/(?P<run>\d+)/rerun-failed-jobs$')
    _JOB_LOG = re.compile(r'^/repos/(?P<full>[^/]+/[^/]+)/actions/jobs/(?P<job>\d+)/logs$')

    def __init__(self) -> None:
        self.user_login = 'tatsh'
        self.user_email: str | None = 'tatsh@example.com'
        self.repos: dict[str, FakeRepo] = {}
        self.listing: list[str] = []
        self.requests: list[tuple[str, str]] = []
        self.repo_gets: list[str] = []
        self.merge_calls: list[tuple[str, int, dict[str, Any]]] = []
        self.close_calls: list[tuple[str, int, dict[str, Any]]] = []
        self.posted_comments: list[tuple[str, int, str]] = []
        self.user_endpoint_hit = False
        self.list_repos_hit = False
        self.list_repos_query: dict[str, str] = {}
        self.gmail = FakeGmail()
        self.notifications: list[dict[str, Any]] = []
        self.threads_marked_done: list[str] = []
        self.thread_delete_error: int | None = None
        self.runs: dict[str, list[dict[str, Any]]] = {}
        self.jobs: dict[int, list[dict[str, Any]]] = {}
        self.job_logs: dict[int, str] = {}
        self.job_log_errors: dict[int, int] = {}
        self.runs_query: dict[str, str] = {}
        self.rerun_calls: list[tuple[str, int]] = []
        self.rerun_errors: dict[int, int] = {}
        self.runs_errors: dict[str, int] = {}

    def add_repo(self, full_name: str, *, listed: bool = True, **kwargs: Any) -> FakeRepo:
        repo = FakeRepo(full_name, **kwargs)
        self.repos[full_name] = repo
        if listed:
            self.listing.append(full_name)
        return repo

    def add_pull(self,
                 full_name: str,
                 number: int,
                 *,
                 user_login: str = 'dependabot[bot]',
                 **kwargs: Any) -> FakePull:
        pull = FakePull(number=number, user_login=user_login, **kwargs)
        self.repos[full_name].pulls.append(pull)
        return pull

    def add_notification(self,
                         full_name: str,
                         number: int,
                         *,
                         thread_id: str,
                         subject_type: str = 'PullRequest',
                         subject_url: str | None = None) -> None:
        self.notifications.append({
            'id': thread_id,
            'repository': {
                'full_name': full_name
            },
            'subject': {
                'type':
                    subject_type,
                'url': (f'https://api.github.com/repos/{full_name}/pulls/{number}'
                        if subject_url is None else subject_url)
            }
        })

    def add_run(self,
                full_name: str,
                run_id: int,
                *,
                attempt: int = 1,
                event: str = 'push',
                workflow: str = 'Tests') -> None:
        self.runs.setdefault(full_name, []).append({
            'event': event,
            'html_url': f'https://github.com/{full_name}/actions/runs/{run_id}',
            'id': run_id,
            'name': workflow,
            'run_attempt': attempt
        })
        self.jobs.setdefault(run_id, [])

    def add_job(self,
                run_id: int,
                job_id: int,
                *,
                conclusion: str = 'failure',
                failed_steps: Sequence[str] = (),
                log: str = '',
                name: str = 'test',
                passed_steps: Sequence[str] = ()) -> None:
        self.jobs.setdefault(run_id, []).append({
            'conclusion':
                conclusion,
            'id':
                job_id,
            'name':
                name,
            'steps': [{
                'conclusion': 'success',
                'name': step
            } for step in passed_steps] + [{
                'conclusion': 'failure',
                'name': step
            } for step in failed_steps]
        })
        self.job_logs[job_id] = log

    def job_log_route(self, url: str) -> tuple[int, str] | None:
        if not (match := self._JOB_LOG.match(urlsplit(url).path)):
            return None
        job_id = int(match['job'])
        self.requests.append(('GET', urlsplit(url).path))
        if (status := self.job_log_errors.get(job_id)) is not None:
            return status, ''
        return 200, self.job_logs.get(job_id, '')

    def _route_actions(self, path: str, query: str) -> tuple[int, Any] | None:
        if (match := self._RUNS.match(path)):
            self.runs_query = {k: v[0] for k, v in parse_qs(query).items()}
            if (status := self.runs_errors.get(match['full'])) is not None:
                return status, {'message': 'Nope.'}
            return 200, {'workflow_runs': self.runs.get(match['full'], [])}
        if (match := self._RUN_JOBS.match(path)):
            return 200, {'jobs': self.jobs.get(int(match['run']), [])}
        if (match := self._RERUN.match(path)):
            run_id = int(match['run'])
            if (status := self.rerun_errors.get(run_id)) is not None:
                return status, {'message': 'Nope.'}
            self.rerun_calls.append((match['full'], run_id))
            return 201, {}
        return None

    def route(self, method: str, url: str, data: bytes | None) -> tuple[int, Any]:
        parts = urlsplit(url)
        path = parts.path
        self.requests.append((method, path))
        if (result := self._route_actions(path, parts.query)) is not None:
            return result
        if path == '/user':
            self.user_endpoint_hit = True
            return 200, {'email': self.user_email, 'login': self.user_login}
        if path == '/user/repos':
            self.list_repos_hit = True
            self.list_repos_query = {k: v[0] for k, v in parse_qs(parts.query).items()}
            return 200, [self.repos[name].payload() for name in self.listing]
        if (result := self._route_notifications(path)) is not None:
            return result
        if (match := self._MERGE.match(path)):
            return self._route_merge(match, data)
        if (match := self._PULL.match(path)):
            return self._route_pull(method, match, data)
        if (match := self._PULLS.match(path)):
            return self._route_pulls(match)
        if (match := self._CONTENTS.match(path)):
            return self._route_contents(match)
        if (match := self._COMMENTS.match(path)):
            return self._route_comments(method, match, data)
        if (match := self._REPO.match(path)):
            self.repo_gets.append(match['full'])
            return 200, self.repos[match['full']].payload(full=True)
        msg = f'Unhandled route: {method} {path}'
        raise AssertionError(msg)

    def _route_notifications(self, path: str) -> tuple[int, Any] | None:
        if path == '/notifications':
            return 200, self.notifications
        if (match := self._THREAD.match(path)):
            if self.thread_delete_error is not None:
                return self.thread_delete_error, {'message': 'thread failed'}
            self.threads_marked_done.append(match['id'])
            return 204, None
        return None

    def _find_pull(self, full: str, number: int) -> FakePull:
        return next(p for p in self.repos[full].pulls if p.number == number)

    def _route_merge(self, match: re.Match[str], data: bytes | None) -> tuple[int, Any]:
        full, number = match['full'], int(match['num'])
        body = json.loads(data) if data else {}
        self.merge_calls.append((full, number, body))
        pull = self._find_pull(full, number)
        if pull.merge_error is not None:
            return pull.merge_error, {'message': 'merge failed'}
        return 200, {'merged': pull.merged}

    def _route_pull(self, method: str, match: re.Match[str], data: bytes | None) -> tuple[int, Any]:
        full, number = match['full'], int(match['num'])
        pull = self._find_pull(full, number)
        if method == 'PATCH':
            self.close_calls.append((full, number, json.loads(data) if data else {}))
            if pull.close_error is not None:
                return pull.close_error, {'message': 'close failed'}
            return 200, {'number': pull.number, 'state': 'closed'}
        if pull.get_error is not None:
            return pull.get_error, {'message': 'pull failed'}
        return 200, {'number': pull.number, 'user': {'login': pull.user_login}}

    def _route_pulls(self, match: re.Match[str]) -> tuple[int, Any]:
        repo = self.repos[match['full']]
        if repo.pulls_error is not None:
            return repo.pulls_error, {'message': 'pulls failed'}
        return 200, [{'number': p.number, 'user': {'login': p.user_login}} for p in repo.pulls]

    def _route_contents(self, match: re.Match[str]) -> tuple[int, Any]:
        repo = self.repos[match['full']]
        path = match['path']
        if path in repo.contents_exc:
            raise repo.contents_exc[path]
        if path in repo.files:
            return 200, {'path': path}
        return 404, {'message': 'Not Found'}

    def _route_comments(self, method: str, match: re.Match[str],
                        data: bytes | None) -> tuple[int, Any]:
        full, number = match['full'], int(match['num'])
        pull = self._find_pull(full, number)
        if method == 'POST':
            body = json.loads(data)['body'] if data else ''
            self.posted_comments.append((full, number, body))
            pull.comments.append(body)
            return 201, {'body': body}
        return 200, [{'body': c} for c in pull.comments]


@pytest.fixture
def empty_keyring(mocker: MockerFixture) -> None:
    mocker.patch('keyring.get_password', return_value=None)


@pytest.fixture
def fake_github(mocker: MockerFixture) -> FakeGitHub:
    fake = FakeGitHub()
    mocker.patch('niquests.AsyncSession', return_value=_FakeAsyncSession(fake))
    return fake
