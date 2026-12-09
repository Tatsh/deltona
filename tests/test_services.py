from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
import logging
import os
import plistlib
import subprocess as sp

import pytest

from deltona.services import (
    SYSTEMD_HARDENING,
    credential_path,
    default_service_kind,
    disable_service,
    enable_service,
    encrypt_credential,
    generate_service,
    generate_timer,
    install_service,
    launchd_label,
    service_executable,
    service_path,
    timer_path,
    uninstall_service,
)

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from deltona.services import ServiceKind


@pytest.mark.parametrize(('platform', 'expected'), [('darwin', 'launchd'),
                                                    ('linux', 'systemd-user')])
def test_default_service_kind(mocker: MockerFixture, platform: str, expected: str) -> None:
    mocker.patch('deltona.services.sys.platform', platform)
    assert default_service_kind() == expected


@pytest.mark.parametrize(('name', 'expected'), [('x', 'sh.tat.deltona.x'),
                                                ('sh.tat.deltona.x', 'sh.tat.deltona.x')])
def test_launchd_label(name: str, expected: str) -> None:
    assert launchd_label(name) == expected


def test_service_path(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    assert service_path('launchd', 'x') == tmp_path / 'Library/LaunchAgents/sh.tat.deltona.x.plist'
    assert service_path('systemd-user', 'x') == tmp_path / '.config/systemd/user/x.service'
    assert service_path('systemd-system', 'x') == Path('/etc/systemd/system/x.service')


def test_service_path_unknown_kind() -> None:
    assert service_path(cast('Any', 'nonsense'), 'x') is None


def test_generate_service_systemd_user() -> None:
    text = generate_service('systemd-user', 'x', ('/bin/thing', 'a b'), description='Sync.')
    assert 'Description=Sync.' in text
    assert "ExecStart=/bin/thing 'a b'" in text
    assert 'WantedBy=default.target' in text
    assert 'User=' not in text


def test_generate_service_systemd_system_user() -> None:
    text = generate_service('systemd-system', 'x', ('/bin/thing',), user='tatsh')
    assert 'User=tatsh' in text
    assert 'WantedBy=multi-user.target' in text


def test_generate_service_extra_lines() -> None:
    text = generate_service('systemd-user',
                            'x', ('/bin/thing',),
                            extra_service_lines=('KillSignal=SIGINT',))
    assert 'KillSignal=SIGINT' in text
    # Extra lines belong to the service rather than to how it is installed.
    assert text.index('KillSignal=SIGINT') < text.index('[Install]')


def test_generate_service_launchd() -> None:
    parsed: dict[str, Any] = plistlib.loads(
        generate_service('launchd', 'x', ('/bin/thing', '--flag'),
                         extra_service_lines=('ignored',)).encode())
    assert parsed['Label'] == 'sh.tat.deltona.x'
    assert parsed['ProgramArguments'] == ['/bin/thing', '--flag']
    assert parsed['KeepAlive'] is True
    assert parsed['RunAtLoad'] is True
    assert 'PATH' in parsed['EnvironmentVariables']


@pytest.mark.parametrize(('kind', 'expected'), [
    ('launchd', ('launchctl', 'bootstrap')),
    ('systemd-system', ('systemctl', 'restart', 'x')),
    ('systemd-user', ('systemctl', '--user', 'restart', 'x')),
])
def test_enable_service(mocker: MockerFixture, tmp_path: Path, kind: str,
                        expected: tuple[str, ...]) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mock_run = mocker.patch('deltona.services.sp.run')
    enable_service(kind, 'x')  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    # A rewritten definition does not reach the process running the old one.
    assert mock_run.call_args.args[0][:len(expected)] == expected


def test_enable_service_launchd_replaces_loaded_job(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mock_run = mocker.patch('deltona.services.sp.run',
                            side_effect=[sp.CalledProcessError(1, 'launchctl'),
                                         mocker.MagicMock()])
    enable_service('launchd', 'x')
    # Booting out a label that was never loaded failed. An unloaded label is the wanted state.
    assert mock_run.call_args_list[0].args[0][1] == 'bootout'
    assert mock_run.call_args_list[-1].args[0][1] == 'bootstrap'


@pytest.mark.parametrize(('kind', 'prefix'), [('systemd-system', ('systemctl',)),
                                              ('systemd-user', ('systemctl', '--user'))])
def test_enable_service_periodic(mocker: MockerFixture, tmp_path: Path, kind: ServiceKind,
                                 prefix: tuple[str, ...]) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mocker.patch('deltona.services._SYSTEMD_SYSTEM_PATH', tmp_path)
    timer = timer_path(kind, 'x')
    assert timer is not None
    timer.parent.mkdir(parents=True, exist_ok=True)
    timer.touch()
    mock_run = mocker.patch('deltona.services.sp.run')
    enable_service(kind, 'x')
    # A periodic service is started by its timer.
    assert [c.args[0] for c in mock_run.call_args_list] == [(*prefix, 'daemon-reload'),
                                                            (*prefix, 'enable', 'x.timer'),
                                                            (*prefix, 'restart', 'x.timer')]


def test_install_service(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mock_enable = mocker.patch('deltona.services.enable_service')
    path = install_service('systemd-user', 'x', ('/bin/thing',))
    assert path.read_text(encoding='utf-8').startswith('[Unit]')
    mock_enable.assert_called_once_with('systemd-user', 'x')


def test_install_service_overwrites_and_restarts(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mock_run = mocker.patch('deltona.services.sp.run')
    install_service('systemd-user', 'x', ('/bin/old',), enable=False)

    path = install_service('systemd-user', 'x', ('/bin/new',))
    text = path.read_text(encoding='utf-8')
    assert '/bin/new' in text
    # The definition is replaced rather than added to, and the running process is replaced with it.
    assert '/bin/old' not in text
    assert mock_run.call_args.args[0] == ('systemctl', '--user', 'restart', 'x')


def test_install_service_no_enable(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mock_enable = mocker.patch('deltona.services.enable_service')
    install_service('systemd-user', 'x', ('/bin/thing',), enable=False)
    mock_enable.assert_not_called()


def test_disable_service_launchd(mocker: MockerFixture) -> None:
    mock_run = mocker.patch('deltona.services.sp.run')
    disable_service('launchd', 'x')
    mock_run.assert_called_once()
    assert mock_run.call_args.args[0][:2] == ('launchctl', 'bootout')


@pytest.mark.parametrize(('kind', 'prefix'), [('systemd-system', ('systemctl',)),
                                              ('systemd-user', ('systemctl', '--user'))])
def test_disable_service(mocker: MockerFixture, kind: ServiceKind, prefix: tuple[str, ...]) -> None:
    mock_run = mocker.patch('deltona.services.sp.run')
    disable_service(kind, 'x')
    # The timer first, or it would start the service again.
    assert [c.args[0]
            for c in mock_run.call_args_list] == [(*prefix, 'disable', '--now', 'x.timer'),
                                                  (*prefix, 'disable', '--now', 'x')]


def test_disable_service_not_loaded(mocker: MockerFixture) -> None:
    mock_run = mocker.patch('deltona.services.sp.run',
                            side_effect=sp.CalledProcessError(1, 'systemctl'))
    disable_service('systemd-user', 'x')
    # A missing timer does not stop the service from being disabled.
    assert mock_run.call_count == 2


def test_disable_service_unknown_kind(mocker: MockerFixture) -> None:
    mocker.patch('deltona.services.sp.run')
    with pytest.raises(UnboundLocalError):
        disable_service(cast('Any', 'nonsense'), 'x')


def test_uninstall_service(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mocker.patch('deltona.services.enable_service')
    mock_run = mocker.patch('deltona.services.sp.run')
    path = install_service('systemd-user', 'x', ('/bin/thing',), enable=False)
    assert uninstall_service('systemd-user', 'x') == path
    assert not path.exists()
    assert mock_run.call_args.args[0] == ('systemctl', '--user', 'daemon-reload')


def test_uninstall_service_system(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services._SYSTEMD_SYSTEM_PATH', tmp_path)
    mock_run = mocker.patch('deltona.services.sp.run')
    path = install_service('systemd-system', 'x', ('/bin/thing',), enable=False)
    assert uninstall_service('systemd-system', 'x') == path
    assert mock_run.call_args.args[0] == ('systemctl', 'daemon-reload')


def test_uninstall_service_missing(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mocker.patch('deltona.services.sp.run')
    assert uninstall_service('systemd-user', 'x') is None


def test_uninstall_service_launchd(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mock_run = mocker.patch('deltona.services.sp.run')
    path = service_path('launchd', 'x')
    path.parent.mkdir(parents=True)
    path.touch()
    assert uninstall_service('launchd', 'x') == path
    assert not path.exists()
    assert mock_run.call_count == 1


def test_uninstall_service_removes_the_timer(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mocker.patch('deltona.services.sp.run')
    path = install_service('systemd-user', 'x', ('/bin/thing',), enable=False, interval=60)
    timer = path.with_suffix('.timer')
    assert timer.exists()
    assert uninstall_service('systemd-user', 'x') == path
    assert not timer.exists()


def test_timer_path(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    assert timer_path('launchd', 'x') is None
    assert timer_path('systemd-user', 'x') == tmp_path / '.config/systemd/user/x.timer'
    assert timer_path('systemd-system', 'x') == Path('/etc/systemd/system/x.timer')


def test_credential_path(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    assert credential_path('systemd-system',
                           'x.keyring') == Path('/etc/credstore.encrypted/x.keyring')
    assert credential_path('systemd-user',
                           'x.keyring') == tmp_path / '.config/credstore.encrypted/x.keyring'


def test_generate_service_network() -> None:
    system = generate_service('systemd-system', 'x', ('/bin/thing',))
    assert 'Wants=network-online.target\nAfter=network-online.target' in system
    # A user manager cannot order itself after a system target.
    assert 'network-online' not in generate_service('systemd-user', 'x', ('/bin/thing',))


def test_generate_service_systemd_options() -> None:
    text = generate_service('systemd-system',
                            'x', ('/bin/thing',),
                            credentials={'keyring': Path('/etc/credstore.encrypted/x.keyring')},
                            environment={'A': 'say "hi" \\ there'},
                            harden=True,
                            read_write_paths=(Path('/srv/data'),))
    assert 'Environment="A=say \\"hi\\" \\\\ there"' in text
    assert 'LoadCredentialEncrypted=keyring:/etc/credstore.encrypted/x.keyring' in text
    assert all(line in text.splitlines() for line in SYSTEMD_HARDENING)
    assert 'ReadWritePaths="/srv/data"' in text
    assert 'Type=simple' in text
    assert 'Restart=on-failure' in text


@pytest.mark.parametrize(('credentials', 'environment', 'expected'), [
    ({
        'keyring': Path('/x.keyring')
    }, {}, 'Environment="PYTHON_KEYRING_BACKEND=systemd_creds_keyring.Keyring"'),
    ({
        'keyring': Path('/x.keyring')
    }, {
        'PYTHON_KEYRING_BACKEND': 'other.Keyring'
    }, 'Environment="PYTHON_KEYRING_BACKEND=other.Keyring"'),
    ({
        'rclone-config-password': Path('/x.password')
    }, {}, None),
])
@pytest.mark.parametrize('kind', ['systemd-system', 'systemd-user'])
def test_generate_service_pins_keyring_backend(kind: ServiceKind, credentials: dict[str, Path],
                                               environment: dict[str, str],
                                               expected: str | None) -> None:
    lines = generate_service(kind,
                             'x', ('/bin/thing',),
                             credentials=credentials,
                             environment=environment).splitlines()
    backend_lines = [line for line in lines if 'PYTHON_KEYRING_BACKEND' in line]
    assert backend_lines == ([expected] if expected else [])


def test_generate_service_harden_only_system() -> None:
    text = generate_service('systemd-user',
                            'x', ('/bin/thing',),
                            harden=True,
                            read_write_paths=(Path('/srv/data'),))
    assert 'ProtectSystem=strict' not in text
    assert 'ReadWritePaths' not in text


def test_generate_service_interval() -> None:
    text = generate_service('systemd-user', 'x', ('/bin/thing',), interval=60)
    assert 'Type=oneshot' in text
    # A timer starts the service. The service does not restart or install into a target.
    assert 'Restart=' not in text
    assert '[Install]' not in text


def test_generate_service_launchd_interval() -> None:
    parsed: dict[str, Any] = plistlib.loads(
        generate_service('launchd', 'x', ('/bin/thing',), environment={
            'A': 'b'
        }, interval=59.6).encode())
    assert parsed['StartInterval'] == 60
    assert 'KeepAlive' not in parsed
    assert parsed['EnvironmentVariables']['A'] == 'b'


def test_generate_timer() -> None:
    assert generate_timer('x', 59.6, description='Every minute.') == (
        '[Unit]\nDescription=Every minute.\n\n[Timer]\nOnBootSec=1min\nOnUnitActiveSec=60s\n'
        'Unit=x.service\n\n[Install]\nWantedBy=timers.target\n')


def test_install_service_interval(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mock_enable = mocker.patch('deltona.services.enable_service')
    path = install_service('systemd-user',
                           'x', ('/bin/thing',),
                           description='Periodic.',
                           interval=120)
    timer = path.with_suffix('.timer').read_text(encoding='utf-8')
    assert 'Description=Periodic.' in timer
    assert 'OnUnitActiveSec=120s' in timer
    mock_enable.assert_called_once_with('systemd-user', 'x')


@pytest.mark.parametrize('disable_error', [None, sp.CalledProcessError(5, ('systemctl',))])
def test_install_service_removes_a_stale_timer(mocker: MockerFixture, tmp_path: Path,
                                               disable_error: Exception | None) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mock_run = mocker.patch('deltona.services.sp.run', side_effect=disable_error)
    path = install_service('systemd-user', 'x', ('/bin/thing',), enable=False, interval=60)
    install_service('systemd-user', 'x', ('/bin/thing',), enable=False)
    # A service that is no longer periodic would otherwise still be started by its old timer.
    assert not path.with_suffix('.timer').exists()
    mock_run.assert_called_once_with(('systemctl', '--user', 'disable', '--now', 'x.timer'),
                                     check=True)


def test_install_service_creates_read_write_paths(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services._SYSTEMD_SYSTEM_PATH', tmp_path / 'units')
    mock_chown = mocker.patch('deltona.services.shutil.chown')
    existing = tmp_path / 'existing'
    existing.mkdir()
    missing = tmp_path / 'missing' / 'deep'
    install_service('systemd-system',
                    'x', ('/bin/thing',),
                    enable=False,
                    harden=True,
                    read_write_paths=(existing, missing),
                    user='svc')
    assert missing.is_dir()
    mock_chown.assert_called_once_with(missing, 'svc', 'svc')


def test_install_service_creates_read_write_paths_without_user(mocker: MockerFixture,
                                                               tmp_path: Path) -> None:
    mocker.patch('deltona.services._SYSTEMD_SYSTEM_PATH', tmp_path / 'units')
    mock_chown = mocker.patch('deltona.services.shutil.chown')
    missing = tmp_path / 'missing'
    install_service('systemd-system',
                    'x', ('/bin/thing',),
                    enable=False,
                    harden=True,
                    read_write_paths=(missing,))
    assert missing.is_dir()
    mock_chown.assert_not_called()


def test_install_service_launchd_interval(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    path = install_service('launchd', 'x', ('/bin/thing',), enable=False, interval=60)
    assert plistlib.loads(path.read_bytes())['StartInterval'] == 60
    assert list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize(('kind', 'expected'), [
    ('systemd-system', ('systemd-creds', 'encrypt', '--name=keyring', '-', '-')),
    ('systemd-user', ('systemd-creds', '--user', 'encrypt', '--name=keyring', '-', '-')),
])
def test_encrypt_credential(mocker: MockerFixture, tmp_path: Path, kind: ServiceKind,
                            expected: tuple[str, ...]) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mocker.patch('deltona.services._SYSTEM_CREDSTORE_PATH', tmp_path / 'credstore')
    mocker.patch('deltona.services.entry_points', return_value=['backend'])
    mock_run = mocker.patch('deltona.services.sp.run',
                            return_value=mocker.MagicMock(stdout=b'encrypted'))
    path = encrypt_credential(kind, 'x.keyring', b'plain', name='keyring')
    assert path == credential_path(kind, 'x.keyring')
    assert path.read_bytes() == b'encrypted'
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert mock_run.call_args.args[0] == expected
    assert mock_run.call_args.kwargs == {'capture_output': True, 'check': True, 'input': b'plain'}
    # Only the credential remains in the directory.
    assert list(path.parent.iterdir()) == [path]


def test_encrypt_credential_replaces_the_old_one(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mocker.patch('deltona.services.sp.run', return_value=mocker.MagicMock(stdout=b'new'))
    path = credential_path('systemd-user', 'x.pass')
    path.parent.mkdir(parents=True)
    path.write_bytes(b'old')
    assert encrypt_credential('systemd-user', 'x.pass', b'plain', name='pass') == path
    assert path.read_bytes() == b'new'


def test_encrypt_credential_failure_keeps_the_old_one(mocker: MockerFixture,
                                                      tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mocker.patch('deltona.services.sp.run',
                 side_effect=sp.CalledProcessError(1, ('systemd-creds',)))
    path = credential_path('systemd-user', 'x.pass')
    path.parent.mkdir(parents=True)
    path.write_bytes(b'old')
    with pytest.raises(sp.CalledProcessError):
        encrypt_credential('systemd-user', 'x.pass', b'plain', name='pass')
    assert path.read_bytes() == b'old'


@pytest.mark.parametrize(('name', 'backends', 'warned'), [
    ('keyring', [], True),
    ('keyring', ['backend'], False),
    ('pass', [], False),
])
def test_encrypt_credential_warns_without_the_backend(mocker: MockerFixture, tmp_path: Path,
                                                      caplog: pytest.LogCaptureFixture, name: str,
                                                      backends: list[str], *, warned: bool) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mock_entry_points = mocker.patch('deltona.services.entry_points', return_value=backends)
    mocker.patch('deltona.services.sp.run', return_value=mocker.MagicMock(stdout=b'x'))
    with caplog.at_level(logging.WARNING, logger='deltona.services'):
        encrypt_credential('systemd-user', 'x', b'plain', name=name)
    assert ('systemd-creds-keyring is not installed' in caplog.text) is warned
    if name == 'keyring':
        mock_entry_points.assert_called_once_with(group='keyring.backends', name='systemd-creds')


def test_service_executable_not_on_path(mocker: MockerFixture) -> None:
    mocker.patch('deltona.services.shutil.which', return_value=None)
    assert service_executable('prog') == 'prog'


@pytest.mark.parametrize(('prefix', 'found'), [('/usr', '/usr/bin/prog'),
                                               ('/venv', '/usr/bin/prog')])
def test_service_executable_outside_virtual_environment(mocker: MockerFixture,
                                                        monkeypatch: pytest.MonkeyPatch,
                                                        prefix: str, found: str) -> None:
    monkeypatch.setattr('sys.base_prefix', '/usr')
    monkeypatch.setattr('sys.prefix', prefix)
    mock_which = mocker.patch('deltona.services.shutil.which', return_value=found)
    assert service_executable('prog') == found
    mock_which.assert_called_once_with('prog')


def test_service_executable_prefers_copy_outside_virtual_environment(
        mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setattr('sys.base_prefix', '/usr')
    monkeypatch.setattr('sys.prefix', '/venv')
    monkeypatch.setenv('PATH', os.pathsep.join(('/venv/bin', '/usr/bin')))
    mock_which = mocker.patch('deltona.services.shutil.which',
                              side_effect=['/venv/bin/prog', '/usr/bin/prog'])
    with caplog.at_level(logging.WARNING, logger='deltona.services'):
        assert service_executable('prog') == '/usr/bin/prog'
    assert mock_which.call_args.kwargs == {'path': '/usr/bin'}
    assert not caplog.text


def test_service_executable_warns_when_only_in_virtual_environment(
        mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setattr('sys.base_prefix', '/usr')
    monkeypatch.setattr('sys.prefix', '/venv')
    monkeypatch.setenv('PATH', '/venv/bin')
    mocker.patch('deltona.services.shutil.which', side_effect=['/venv/bin/prog', None])
    with caplog.at_level(logging.WARNING, logger='deltona.services'):
        assert service_executable('prog') == '/venv/bin/prog'
    assert 'from a virtual environment' in caplog.text
