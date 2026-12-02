from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any
import json
import plistlib
import subprocess as sp

import click
import keyring.errors
import pytest

from deltona.commands.service_flags import (
    ServicePlan,
    ServiceSettings,
    keyring_credential,
    keyring_secret,
    service_flags,
)
from deltona.services import credential_path, service_path

if TYPE_CHECKING:
    from pathlib import Path

    from click.testing import CliRunner
    from pytest_mock import MockerFixture

    from deltona.services import ServiceKind


def _build(ctx: click.Context, settings: ServiceSettings) -> ServicePlan:
    user = ctx.params['user_']
    return ServicePlan(
        command=('/bin/thing', '-u', user),
        name=settings.name or f'thing-{user}',
        options={
            'description': 'Thing.',
            'interval': ctx.params['interval'],
            'user': settings.service_user
        },
        secrets={
            'keyring':
                partial(keyring_credential,
                        {'svc': {
                            user: partial(keyring_secret, 'svc', user, 'Secret')
                        }})
        })


@click.command()
@service_flags(_build)
@click.option('-d', '--debug', is_flag=True)
@click.option('--interval', type=float)
@click.option('-u', '--user', 'user_', default='nobody')
def thing_main(user_: str, interval: float | None = None, *, debug: bool = False) -> None:
    click.echo(f'Ran as {user_}.')


def _patch_locations(mocker: MockerFixture, tmp_path: Path) -> Any:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mocker.patch('deltona.services._SYSTEMD_SYSTEM_PATH', tmp_path / 'system')
    mocker.patch('deltona.services._SYSTEM_CREDSTORE_PATH', tmp_path / 'credstore')
    mocker.patch('deltona.services.entry_points', return_value=['backend'])
    mocker.patch('deltona.commands.service_flags.setup_logging')
    return mocker.patch('deltona.services.sp.run', return_value=mocker.MagicMock(stdout=b'enc'))


def test_keyring_secret(mocker: MockerFixture) -> None:
    mock_get = mocker.patch('keyring.get_password', return_value='stored')
    mock_prompt = mocker.patch('deltona.commands.service_flags.click.prompt')
    assert keyring_secret('svc', 'alice', 'Secret') == 'stored'
    mock_get.assert_called_once_with('svc', 'alice')
    mock_prompt.assert_not_called()


@pytest.mark.parametrize('outcome', [{
    'return_value': None
}, {
    'return_value': ''
}, {
    'side_effect': keyring.errors.KeyringError
}])
def test_keyring_secret_prompts(mocker: MockerFixture, outcome: dict[str, Any]) -> None:
    mocker.patch('keyring.get_password', **outcome)
    mock_prompt = mocker.patch('deltona.commands.service_flags.click.prompt', return_value='typed')
    assert keyring_secret('svc', 'alice', 'Secret') == 'typed'
    mock_prompt.assert_called_once_with('Secret', hide_input=True)


def test_keyring_credential() -> None:
    assert keyring_credential({
        'b': {
            'x': lambda: '1'
        },
        'a': {
            'z': lambda: '2',
            'y': lambda: '3'
        }
    }) == b'{"a": {"y": "3", "z": "2"}, "b": {"x": "1"}}'


def test_runs_the_command_without_an_action(runner: CliRunner, mocker: MockerFixture,
                                            tmp_path: Path) -> None:
    mock_run = _patch_locations(mocker, tmp_path)
    result = runner.invoke(thing_main, ['-u', 'alice', '-k', 'systemd-user', '--name', 'x'])
    assert result.exit_code == 0, result.output
    assert result.output == 'Ran as alice.\n'
    mock_run.assert_not_called()


@pytest.mark.parametrize('args', [['--generate-service', '-k', 'systemd-system', '-u', 'alice'],
                                  ['-u', 'alice', '-k', 'systemd-system', '--generate-service']])
def test_generate_systemd_system(runner: CliRunner, mocker: MockerFixture, tmp_path: Path,
                                 args: list[str]) -> None:
    mock_run = _patch_locations(mocker, tmp_path)
    mock_get = mocker.patch('keyring.get_password')

    result = runner.invoke(thing_main, [*args, '--service-user', 'svc'])
    assert result.exit_code == 0, result.output
    # The action sees every value, wherever the value was typed.
    assert result.output.startswith(f'# {tmp_path / "system" / "thing-alice.service"}\n[Unit]\n')
    assert 'ExecStart=/bin/thing -u alice' in result.output
    assert 'User=svc' in result.output
    assert (f'LoadCredentialEncrypted=keyring:{tmp_path / "credstore" / "thing-alice.keyring"}'
            in result.output)
    assert 'Ran as' not in result.output
    assert '.timer' not in result.output
    mock_get.assert_not_called()
    mock_run.assert_not_called()


def test_generate_systemd_user_interval(runner: CliRunner, mocker: MockerFixture,
                                        tmp_path: Path) -> None:
    _patch_locations(mocker, tmp_path)

    result = runner.invoke(thing_main,
                           ['--generate-service', '-k', 'systemd-user', '--interval', '60'])
    assert result.exit_code == 0, result.output
    timer = tmp_path / '.config' / 'systemd' / 'user' / 'thing-nobody.timer'
    assert f'\n# {timer}\n[Unit]\nDescription=Thing.\n' in result.output
    assert 'OnUnitActiveSec=60s' in result.output
    assert 'Type=oneshot' in result.output


def test_generate_launchd(runner: CliRunner, mocker: MockerFixture, tmp_path: Path) -> None:
    _patch_locations(mocker, tmp_path)

    result = runner.invoke(thing_main, ['--generate-service', '-k', 'launchd'])
    assert result.exit_code == 0, result.output
    parsed: dict[str, Any] = plistlib.loads(result.output.encode())
    assert parsed['Label'] == 'sh.tat.deltona.thing-nobody'
    assert parsed['ProgramArguments'] == ['/bin/thing', '-u', 'nobody']


def test_generate_default_kind(runner: CliRunner, mocker: MockerFixture, tmp_path: Path) -> None:
    _patch_locations(mocker, tmp_path)
    mocker.patch('deltona.services.sys.platform', 'linux')

    result = runner.invoke(thing_main, ['--generate-service'])
    assert result.exit_code == 0, result.output
    assert result.output.startswith(f'# {service_path("systemd-user", "thing-nobody")}\n')


def test_resilient_parsing_does_not_act(mocker: MockerFixture, tmp_path: Path) -> None:
    mock_run = _patch_locations(mocker, tmp_path)
    mock_echo = mocker.patch('deltona.commands.service_flags.click.echo')
    thing_main.make_context('thing', ['--install-service', '-k', 'systemd-user'],
                            resilient_parsing=True)
    mock_echo.assert_not_called()
    mock_run.assert_not_called()


def test_install_systemd_system(runner: CliRunner, mocker: MockerFixture, tmp_path: Path) -> None:
    mock_run = _patch_locations(mocker, tmp_path)
    mocker.patch('keyring.get_password', return_value='secret')

    result = runner.invoke(
        thing_main, ['--install-service', '-k', 'systemd-system', '-u', 'alice', '--name', 'x'])
    assert result.exit_code == 0, result.output
    unit = tmp_path / 'system' / 'x.service'
    credential = tmp_path / 'credstore' / 'x.keyring'
    assert result.output == f'Installed {unit}.\n'
    assert credential.read_bytes() == b'enc'
    assert f'LoadCredentialEncrypted=keyring:{credential}' in unit.read_text(encoding='utf-8')
    calls = [c.args[0] for c in mock_run.call_args_list]
    assert calls[0] == ('systemd-creds', 'encrypt', '--name=keyring', '-', '-')
    assert json.loads(mock_run.call_args_list[0].kwargs['input']) == {'svc': {'alice': 'secret'}}
    assert calls[1:] == [('systemctl', 'daemon-reload'), ('systemctl', 'enable', 'x'),
                         ('systemctl', 'restart', 'x')]


def test_install_prompts_for_a_missing_secret(runner: CliRunner, mocker: MockerFixture,
                                              tmp_path: Path) -> None:
    mock_run = _patch_locations(mocker, tmp_path)
    mocker.patch('keyring.get_password', return_value=None)

    result = runner.invoke(thing_main, ['--install-service', '-k', 'systemd-user', '--no-enable'],
                           input='typed\n')
    assert result.exit_code == 0, result.output
    assert 'Secret: ' in result.output
    assert 'typed' not in result.output
    assert json.loads(mock_run.call_args.kwargs['input']) == {'svc': {'nobody': 'typed'}}
    # Only the credential was encrypted, and no unit was started.
    assert mock_run.call_args.args[0][:2] == ('systemd-creds', '--user')
    assert mock_run.call_count == 1
    assert credential_path('systemd-user', 'thing-nobody.keyring').exists()


def test_install_launchd_reads_no_secrets(runner: CliRunner, mocker: MockerFixture,
                                          tmp_path: Path) -> None:
    mock_run = _patch_locations(mocker, tmp_path)
    mock_get = mocker.patch('keyring.get_password')

    result = runner.invoke(thing_main, ['--install-service', '-k', 'launchd'])
    assert result.exit_code == 0, result.output
    path = service_path('launchd', 'thing-nobody')
    assert result.output == f'Installed {path}.\n'
    mock_get.assert_not_called()
    assert [c.args[0][:2] for c in mock_run.call_args_list] == [('launchctl', 'bootout'),
                                                                ('launchctl', 'bootstrap')]


@pytest.mark.parametrize(('error', 'expected'), [
    (sp.CalledProcessError(
        1, ('systemd-creds', 'encrypt')), '`systemd-creds encrypt` exited with status 1.'),
    (FileNotFoundError(2, 'No such file or directory',
                       'systemd-creds'), 'systemd-creds is not installed.'),
    (PermissionError(13, 'Permission denied', '/etc/credstore.encrypted'), 'Permission denied'),
])
def test_install_errors(runner: CliRunner, mocker: MockerFixture, tmp_path: Path, error: Exception,
                        expected: str) -> None:
    mock_run = _patch_locations(mocker, tmp_path)
    mock_run.side_effect = error
    mocker.patch('keyring.get_password', return_value='secret')

    result = runner.invoke(thing_main, ['--install-service', '-k', 'systemd-system'])
    assert result.exit_code == 1
    assert expected in result.output
    assert 'Aborted!' in result.output
    assert not service_path('systemd-system', 'thing-nobody').exists()


@pytest.mark.parametrize('kind', ['systemd-system', 'systemd-user'])
def test_uninstall_removes_credentials(runner: CliRunner, mocker: MockerFixture, tmp_path: Path,
                                       kind: ServiceKind) -> None:
    mocker.patch('keyring.get_password', return_value='secret')
    mock_run = _patch_locations(mocker, tmp_path)
    assert runner.invoke(thing_main, ['--install-service', '-k', kind]).exit_code == 0
    unit = service_path(kind, 'thing-nobody')
    credential = credential_path(kind, 'thing-nobody.keyring')
    assert credential.exists()
    mock_run.reset_mock()

    result = runner.invoke(thing_main, ['--uninstall-service', '-k', kind])
    assert result.exit_code == 0, result.output
    assert result.output == f'Removed {unit}.\n'
    assert not unit.exists()
    assert not credential.exists()
    assert mock_run.call_args.args[0][-1] == 'daemon-reload'


def test_uninstall_launchd(runner: CliRunner, mocker: MockerFixture, tmp_path: Path) -> None:
    _patch_locations(mocker, tmp_path)
    assert runner.invoke(thing_main, ['--install-service', '-k', 'launchd']).exit_code == 0

    result = runner.invoke(thing_main, ['--uninstall-service', '-k', 'launchd'])
    assert result.exit_code == 0, result.output
    assert not service_path('launchd', 'thing-nobody').exists()


def test_uninstall_missing(runner: CliRunner, mocker: MockerFixture, tmp_path: Path) -> None:
    _patch_locations(mocker, tmp_path)

    result = runner.invoke(thing_main, ['--uninstall-service', '-k', 'systemd-user', '-u', 'bob'])
    assert result.exit_code == 1
    assert result.output == 'The systemd-user service thing-bob does not exist.\n'
