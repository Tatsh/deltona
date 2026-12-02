from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
import getpass
import json
import logging
import os
import plistlib
import subprocess as sp

import pytest

from deltona.commands.admin import (
    clean_old_kernels_and_modules_main,
    generate_html_dir_tree_main,
    kconfig_to_commands_main,
    kconfig_to_json_main,
    list_luks_dead_disks_main,
    patch_bundle_main,
    rclone_bisyncd_main,
    rclone_download_main,
    rclone_drive_changes_main,
    reset_tpm_enrollments_main,
    show_disks_main,
    slug_rename_main,
    smv_main,
)
from deltona.rclone import AlreadyRunning, InvalidCredentials, default_service_name
from deltona.system import DeadLUKSEntry, MultipleKeySlots, get_disks

if TYPE_CHECKING:
    from click.testing import CliRunner
    from pytest_mock import MockerFixture

pytestmark = pytest.mark.usefixtures('empty_keyring')


def test_reset_tpm_enrollments_main_success(mocker: MockerFixture, runner: CliRunner,
                                            tmp_path: Path) -> None:
    mock_reset = mocker.patch('deltona.commands.admin.reset_tpm_enrollment')
    mock_reset.return_value = 0
    fake_crypttab = tmp_path / 'crypttab'
    fake_crypttab.touch()

    result = runner.invoke(reset_tpm_enrollments_main, ['uuid1', '--crypttab', str(fake_crypttab)])
    assert result.exit_code == 0
    mock_reset.assert_called_once()


def test_reset_tpm_enrollments_main_all(mocker: MockerFixture, runner: CliRunner,
                                        tmp_path: Path) -> None:
    mock_reset = mocker.patch('deltona.commands.admin.reset_tpm_enrollment')
    mock_reset.return_value = 0
    fake_crypttab = tmp_path / 'crypttab'
    fake_crypttab.write_text('# fake-crypttab\n'
                             'name1 UUID=uuid1 /dev/mapper/crypt-root tpm2-device=auto\n'
                             'name2 UUID=uuid2 /dev/mapper/crypt-root tpm2-device=auto\n'
                             '# UUID=uuid3 /dev/mapper/crypt-root tpm2-device=auto')

    result = runner.invoke(reset_tpm_enrollments_main, ['-a', '--crypttab', str(fake_crypttab)])
    assert result.exit_code == 0
    mock_reset.assert_has_calls(
        [mocker.call('uuid1', dry_run=True),
         mocker.call('uuid2', dry_run=True)])


def test_reset_tpm_enrollments_main_exception(mocker: MockerFixture, runner: CliRunner,
                                              tmp_path: Path) -> None:
    mock_reset = mocker.patch('deltona.commands.admin.reset_tpm_enrollment')
    mock_reset.side_effect = MultipleKeySlots('Unexpected error')
    fake_crypttab = tmp_path / 'crypttab'
    fake_crypttab.touch()

    result = runner.invoke(reset_tpm_enrollments_main, ['uuid1', '--crypttab', str(fake_crypttab)])
    assert result.exit_code == 0
    assert 'Cannot reset TPM enrolment for' in result.output


def test_list_luks_dead_disks_main(mocker: MockerFixture, runner: CliRunner) -> None:
    mocker.patch('deltona.commands.admin.os.geteuid', return_value=0)
    mocker.patch('deltona.commands.admin.dead_luks_entries',
                 return_value=iter((DeadLUKSEntry(is_open=True, name='open', uuid='u1'),
                                    DeadLUKSEntry(is_open=False, name='gone', uuid='u2'))))
    result = runner.invoke(list_luks_dead_disks_main)
    assert result.exit_code == 1
    assert result.output == 'u1\topen\tOPEN BUT UNBACKED\nu2\tgone\tmissing\n'


def test_list_luks_dead_disks_main_none(mocker: MockerFixture, runner: CliRunner) -> None:
    mocker.patch('deltona.commands.admin.os.geteuid', return_value=0)
    mocker.patch('deltona.commands.admin.dead_luks_entries', return_value=iter(()))
    result = runner.invoke(list_luks_dead_disks_main)
    assert result.exit_code == 0
    assert not result.output


def test_list_luks_dead_disks_main_not_root(mocker: MockerFixture, runner: CliRunner) -> None:
    mocker.patch('deltona.commands.admin.os.geteuid', return_value=1000)
    mock_entries = mocker.patch('deltona.commands.admin.dead_luks_entries')
    result = runner.invoke(list_luks_dead_disks_main)
    assert result.exit_code == 1
    assert 'Root privileges are required.' in result.output
    mock_entries.assert_not_called()


@pytest.mark.parametrize(('error', 'message'), [
    (sp.CalledProcessError(4, ('blkid',), '', 'bad\n'), 'blkid exited with status 4 (bad).'),
    (FileNotFoundError(2, 'No such file', '/etc/crypttab'), '/etc/crypttab does not exist.'),
    (FileNotFoundError(2, 'No such file', 'blkid'), 'blkid is not installed.'),
])
def test_list_luks_dead_disks_main_errors(mocker: MockerFixture, runner: CliRunner,
                                          error: Exception, message: str) -> None:
    mocker.patch('deltona.commands.admin.os.geteuid', return_value=0)
    mocker.patch('deltona.commands.admin.dead_luks_entries', side_effect=error)
    result = runner.invoke(list_luks_dead_disks_main)
    assert result.exit_code == 1
    assert message in result.output


def test_show_disks_main(mocker: MockerFixture, runner: CliRunner, fake_sysfs: tuple[Path,
                                                                                     Path]) -> None:
    mocker.patch('deltona.commands.admin.get_disks', side_effect=lambda: get_disks(*fake_sysfs))
    result = runner.invoke(show_disks_main)
    assert result.exit_code == 0
    assert result.output.splitlines() == [
        ('sdb  [ ------ GB]   --                            --                  '
         'pci0000:00/0000:00:14.0/usb1/1-1/host6/target6:0:0/6:0:0:0/block/sdb'),
        ('sda  [____1.0_TB]   Samsung SSD 860 EVO 1TB       S3Z9NB0K123456X     '
         'pci0000:00/0000:00:17.0/ata1/host0/target0:0:0/0:0:0:0/block/sda /dev/mapper/root'
         '         ata1'),
        ('sdc  [ ------ GB]   WDC_WD40EFRX                  --                  '
         'pci0000:00/0000:00:17.0/ata2/host1/target1:0:0/1:0:0:0/block/sdc'
         '                          ata2'),
    ]


def test_clean_old_kernels_and_modules_main_success(mocker: MockerFixture, runner: CliRunner,
                                                    tmp_path: Path) -> None:
    mock_clean = mocker.patch('deltona.commands.admin.clean_old_kernels_and_modules')
    mock_clean.return_value = ['a']
    modules = tmp_path / 'modules'
    modules.mkdir()

    result = runner.invoke(clean_old_kernels_and_modules_main, [str(tmp_path), '-m', str(modules)])
    assert result.exit_code == 0
    mock_clean.assert_called_once()


def test_slug_rename_main_success(mocker: MockerFixture, runner: CliRunner) -> None:
    mock_slug_rename = mocker.patch('deltona.commands.admin.slug_rename')
    mock_slug_rename.return_value = 0

    result = runner.invoke(slug_rename_main, ['old-slug', 'new-slug'])
    assert result.exit_code == 0
    mock_slug_rename.assert_has_calls(
        [mocker.call('old-slug', no_lower=False),
         mocker.call('new-slug', no_lower=False)])
    assert 'old-slug ->' not in result.output


def test_slug_rename_main_success_verbose(mocker: MockerFixture, runner: CliRunner) -> None:
    mock_slug_rename = mocker.patch('deltona.commands.admin.slug_rename')
    mock_slug_rename.return_value = 0

    result = runner.invoke(slug_rename_main, ['old-slug', 'new-slug', '-v'])
    assert result.exit_code == 0
    mock_slug_rename.assert_has_calls(
        [mocker.call('old-slug', no_lower=False),
         mocker.call('new-slug', no_lower=False)])
    assert 'old-slug ->' in result.output
    assert 'new-slug ->' in result.output


def test_patch_bundle_main_success(mocker: MockerFixture, runner: CliRunner) -> None:
    mock_patch_bundle = mocker.patch('deltona.commands.admin.patch_macos_bundle_info_plist')
    mock_patch_bundle.return_value = 0

    result = runner.invoke(patch_bundle_main, ['bundle-path'])
    assert result.exit_code == 0
    data: dict[str, Any] = {}
    mock_patch_bundle.assert_called_once_with(Path('bundle-path'), **data)


def test_patch_bundle_main_adds_retina(mocker: MockerFixture, runner: CliRunner) -> None:
    mock_patch_bundle = mocker.patch('deltona.commands.admin.patch_macos_bundle_info_plist')
    mock_patch_bundle.return_value = 0

    result = runner.invoke(patch_bundle_main, ['bundle-path', '--retina'])
    assert result.exit_code == 0
    data: dict[str, Any] = {'NSHighResolutionCapable': True}
    mock_patch_bundle.assert_called_once_with(Path('bundle-path'), **data)


def test_patch_bundle_main_adds_env_vars(mocker: MockerFixture, runner: CliRunner) -> None:
    mock_patch_bundle = mocker.patch('deltona.commands.admin.patch_macos_bundle_info_plist')
    mock_patch_bundle.return_value = 0

    result = runner.invoke(patch_bundle_main, ['bundle-path', '-E', 'key1', 'value1'])
    assert result.exit_code == 0
    data: dict[str, Any] = {'LSEnvironment': {'key1': 'value1'}}
    mock_patch_bundle.assert_called_once_with(Path('bundle-path'), **data)


def test_kconfig_to_commands_main_success(mocker: MockerFixture, runner: CliRunner) -> None:
    mock_kconfig_to_commands = mocker.patch('deltona.commands.admin.get_kwriteconfig_commands')
    mock_kconfig_to_commands.return_value = ['a']
    mock_kdeglobals = mocker.MagicMock()
    mock_path = mocker.patch('deltona.commands.admin.Path')
    mock_path.home.return_value.__truediv__.return_value.glob.return_value = []
    mock_path.home.return_value.__truediv__.return_value = mock_kdeglobals
    result = runner.invoke(kconfig_to_commands_main, ['-a'])
    assert result.exit_code == 0
    mock_kconfig_to_commands.assert_called_once_with(mock_kdeglobals)


def test_kconfig_to_commands_main_file_arg(mocker: MockerFixture, runner: CliRunner,
                                           tmp_path: Path) -> None:
    mock_kconfig_to_commands = mocker.patch('deltona.commands.admin.get_kwriteconfig_commands')
    mock_kconfig_to_commands.return_value = ['a']
    mock_file = tmp_path / 'filename'
    mock_file.write_text('content')
    result = runner.invoke(kconfig_to_commands_main, [str(mock_file)])
    assert result.exit_code == 0
    mock_kconfig_to_commands.assert_called_once_with(mock_file)


def test_kconfig_to_json_main_all(mocker: MockerFixture, runner: CliRunner, tmp_path: Path) -> None:
    mock_kconfig_to_json = mocker.patch('deltona.commands.admin.get_kconfig_dict')
    mock_kconfig_to_json.return_value = {}
    mock_path = mocker.patch('deltona.commands.admin.Path')
    result = runner.invoke(kconfig_to_json_main, ['--all'])
    assert result.exit_code == 0
    mock_kconfig_to_json.assert_called_with(mock_path.home.return_value.__truediv__.return_value)


def test_kconfig_to_json_main_file_arg(mocker: MockerFixture, runner: CliRunner,
                                       tmp_path: Path) -> None:
    mock_kconfig_to_json = mocker.patch('deltona.commands.admin.get_kconfig_dict')
    mock_kconfig_to_json.return_value = {}
    mock_file = tmp_path / 'filename'
    mock_file.write_text('content')
    result = runner.invoke(kconfig_to_json_main, [str(mock_file)])
    assert result.exit_code == 0
    mock_kconfig_to_json.assert_called_once_with(mock_file)


def test_generate_html_dir_tree_main_success(mocker: MockerFixture, runner: CliRunner,
                                             tmp_path: Path) -> None:
    mock_generate_html_dir_tree = mocker.patch('deltona.commands.admin.generate_html_dir_tree')
    mock_generate_html_dir_tree.return_value = '<html></html>'
    mock_output = tmp_path / 'output.html'
    result = runner.invoke(generate_html_dir_tree_main, [str(tmp_path), '-o', str(mock_output)])
    assert result.exit_code == 0
    mock_generate_html_dir_tree.assert_called_once_with(tmp_path, follow_symlinks=False, depth=2)


def _make_smv_clients(mocker: MockerFixture, count: int) -> list[Any]:
    clients = [mocker.MagicMock() for _ in range(count)]
    for client in clients:
        client.__enter__.return_value = client
        client.__exit__.return_value = False
    return clients


def test_smv_main_success(mocker: MockerFixture, runner: CliRunner, tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mock_paramiko = mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mock_smv = mocker.patch('deltona.commands.admin.secure_move_path')
    mock_smv.return_value = 0
    tmp_src = tmp_path / 'src'
    tmp_src.mkdir()

    result = runner.invoke(smv_main, ['--no-ssh-config', str(tmp_src), 'some_host:dst'])
    assert result.exit_code == 0, result.output
    mock_paramiko.assert_called_once_with()
    mock_smv.assert_called_once_with(mock_client,
                                     tmp_src,
                                     'dst',
                                     bandwidth_limit_kbits=None,
                                     dry_run=False,
                                     preserve_stats=False)
    mock_client.load_system_host_keys.assert_called_once()
    mock_client.connect.assert_called_once_with('some_host',
                                                22,
                                                None,
                                                compress=False,
                                                key_filename=None,
                                                timeout=2.0)


def test_smv_main_parses_user_at_host(mocker: MockerFixture, runner: CliRunner,
                                      tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(
        smv_main,
        ['--no-ssh-config', str(tmp_src), 'alice@host.example.com:/srv'])
    assert result.exit_code == 0, result.output
    args, _ = mock_client.connect.call_args
    assert args[0] == 'host.example.com'
    assert args[2] == 'alice'


def test_smv_main_reads_ssh_config(mocker: MockerFixture, runner: CliRunner,
                                   tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    cfg_file = tmp_path / 'ssh_config'
    cfg_file.write_text(
        'Host limelight\n  HostName 192.168.1.10\n  User tatsh\n  Port 2200\n'
        '  IdentityFile /home/tatsh/.ssh/id_ed25519\n  Compression yes\n  ConnectTimeout 7\n',
        encoding='utf-8')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main, ['-F', str(cfg_file), str(tmp_src), 'limelight:~/Downloads/'])
    assert result.exit_code == 0, result.output
    mock_client.connect.assert_called_once_with('192.168.1.10',
                                                2200,
                                                'tatsh',
                                                compress=True,
                                                key_filename='/home/tatsh/.ssh/id_ed25519',
                                                timeout=7.0)


def test_smv_main_explicit_flags_beat_ssh_config(mocker: MockerFixture, runner: CliRunner,
                                                 tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    cfg_file = tmp_path / 'ssh_config'
    cfg_file.write_text(
        'Host limelight\n  HostName config-host\n  User config-user\n  Port 2200\n'
        '  IdentityFile /from/config\n  Compression no\n  ConnectTimeout 7\n',
        encoding='utf-8')
    explicit_key = tmp_path / 'explicit_key'
    explicit_key.touch()
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main, [
        '-F',
        str(cfg_file), '-P', '2022', '-i',
        str(explicit_key), '-t', '15', '-C',
        str(tmp_src), 'cli-user@limelight:~/d/'
    ])
    assert result.exit_code == 0, result.output
    mock_client.connect.assert_called_once_with('config-host',
                                                2022,
                                                'cli-user',
                                                compress=True,
                                                key_filename=str(explicit_key),
                                                timeout=15.0)


def test_smv_main_no_ssh_config_skips_lookup(mocker: MockerFixture, runner: CliRunner,
                                             tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    fake_home = tmp_path / 'home'
    (fake_home / '.ssh').mkdir(parents=True)
    (fake_home / '.ssh' / 'config').write_text('Host *\n  Port 9999\n', encoding='utf-8')
    mocker.patch('deltona.commands.admin.Path.home', return_value=fake_home)
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main, ['--no-ssh-config', str(tmp_src), 'host:dst'])
    assert result.exit_code == 0, result.output
    mock_client.connect.assert_called_once_with('host',
                                                22,
                                                None,
                                                compress=False,
                                                key_filename=None,
                                                timeout=2.0)


def test_smv_main_loads_explicit_f_file(mocker: MockerFixture, runner: CliRunner,
                                        tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()
    cfg_file = tmp_path / 'ssh_config'
    cfg_file.write_text('Host limelight\n  HostName 10.0.0.1\n  User tatsh\n  Port 2200\n',
                        encoding='utf-8')

    result = runner.invoke(smv_main, ['-F', str(cfg_file), str(tmp_src), 'limelight:dst'])
    assert result.exit_code == 0, result.output
    mock_client.connect.assert_called_once_with('10.0.0.1',
                                                2200,
                                                'tatsh',
                                                compress=False,
                                                key_filename=None,
                                                timeout=2.0)


def test_smv_main_default_ssh_config_loaded(mocker: MockerFixture, runner: CliRunner,
                                            tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    fake_home = tmp_path / 'home'
    (fake_home / '.ssh').mkdir(parents=True)
    (fake_home / '.ssh' / 'config').write_text(
        'Host limelight\n  HostName 10.0.0.1\n  User tatsh\n', encoding='utf-8')
    mocker.patch('deltona.commands.admin.Path.home', return_value=fake_home)
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main, [str(tmp_src), 'limelight:dst'])
    assert result.exit_code == 0, result.output
    args, _ = mock_client.connect.call_args
    assert args[0] == '10.0.0.1'
    assert args[2] == 'tatsh'


def test_smv_main_missing_default_ssh_config_noop(mocker: MockerFixture, runner: CliRunner,
                                                  tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    fake_home = tmp_path / 'home'
    fake_home.mkdir()
    mocker.patch('deltona.commands.admin.Path.home', return_value=fake_home)
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main, [str(tmp_src), 'host:dst'])
    assert result.exit_code == 0, result.output
    mock_client.connect.assert_called_once_with('host',
                                                22,
                                                None,
                                                compress=False,
                                                key_filename=None,
                                                timeout=2.0)


def test_smv_main_o_overrides_ssh_config(mocker: MockerFixture, runner: CliRunner,
                                         tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    cfg_file = tmp_path / 'ssh_config'
    cfg_file.write_text(
        'Host limelight\n  HostName config-host\n  User config-user\n  Port 2200\n'
        '  Compression no\n',
        encoding='utf-8')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main, [
        '-F',
        str(cfg_file), '-o', 'User=alice', '-o', 'Port=3300', '-o', 'Compression=yes',
        str(tmp_src), 'limelight:dst'
    ])
    assert result.exit_code == 0, result.output
    mock_client.connect.assert_called_once_with('config-host',
                                                3300,
                                                'alice',
                                                compress=True,
                                                key_filename=None,
                                                timeout=2.0)


def test_smv_main_o_identityfile(mocker: MockerFixture, runner: CliRunner, tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(
        smv_main, ['--no-ssh-config', '-o', 'IdentityFile=/keys/from-o',
                   str(tmp_src), 'host:dst'])
    assert result.exit_code == 0, result.output
    _, kwargs = mock_client.connect.call_args
    assert kwargs['key_filename'] == '/keys/from-o'


def test_smv_main_explicit_beats_o(mocker: MockerFixture, runner: CliRunner,
                                   tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(
        smv_main, ['--no-ssh-config', '-o', 'Port=2200', '-P', '4444',
                   str(tmp_src), 'host:dst'])
    assert result.exit_code == 0, result.output
    args, _ = mock_client.connect.call_args
    assert args[1] == 4444


def test_smv_main_o_unknown_key_rejected(mocker: MockerFixture, runner: CliRunner,
                                         tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main,
                           ['--no-ssh-config', '-o', 'KexAlgorithms=foo',
                            str(tmp_src), 'host:dst'])
    assert result.exit_code != 0
    assert 'unsupported ssh option' in result.output.lower()


def test_smv_main_o_malformed_rejected(mocker: MockerFixture, runner: CliRunner,
                                       tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main,
                           ['--no-ssh-config', '-o', 'NoEqualsSign',
                            str(tmp_src), 'host:dst'])
    assert result.exit_code != 0
    assert 'expected KEY=VALUE' in result.output


def test_smv_main_v_aliases_debug(mocker: MockerFixture, runner: CliRunner, tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    setup_mock = mocker.patch('deltona.commands.admin.setup_logging')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main, ['--no-ssh-config', '-v', str(tmp_src), 'host:dst'])
    assert result.exit_code == 0, result.output
    _, kwargs = setup_mock.call_args
    assert kwargs['debug'] is True


def test_smv_main_q_silences_info_logs(mocker: MockerFixture, runner: CliRunner, tmp_path: Path,
                                       caplog: pytest.LogCaptureFixture) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.setup_logging')
    mock_smv = mocker.patch('deltona.commands.admin.secure_move_path')
    mock_smv.side_effect = lambda *_args, **_kwargs: logging.getLogger('deltona.probe').info(
        'q-probe')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    caplog.set_level(logging.INFO, logger='deltona')
    result = runner.invoke(smv_main, ['--no-ssh-config', '-q', str(tmp_src), 'host:dst'])
    assert result.exit_code == 0, result.output
    assert not any(r.message == 'q-probe' for r in caplog.records)


def test_smv_main_q_silenced_by_v(mocker: MockerFixture, runner: CliRunner, tmp_path: Path,
                                  caplog: pytest.LogCaptureFixture) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.setup_logging')
    mock_smv = mocker.patch('deltona.commands.admin.secure_move_path')
    mock_smv.side_effect = lambda *_args, **_kwargs: logging.getLogger('deltona.probe').info(
        'qv-probe')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    caplog.set_level(logging.INFO, logger='deltona')
    result = runner.invoke(smv_main, ['--no-ssh-config', '-q', '-v', str(tmp_src), 'host:dst'])
    assert result.exit_code == 0, result.output
    assert any(r.message == 'qv-probe' for r in caplog.records)


def test_smv_main_l_propagates_to_secure_move_path(mocker: MockerFixture, runner: CliRunner,
                                                   tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mock_smv = mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main, ['--no-ssh-config', '-l', '2048', str(tmp_src), 'host:dst'])
    assert result.exit_code == 0, result.output
    _, kwargs = mock_smv.call_args
    assert kwargs['bandwidth_limit_kbits'] == 2048


def test_smv_main_b_accepted(mocker: MockerFixture, runner: CliRunner, tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main, ['--no-ssh-config', '-B', str(tmp_src), 'host:dst'])
    assert result.exit_code == 0, result.output
    assert mock_client.connect.called


def test_smv_main_j_single_hop(mocker: MockerFixture, runner: CliRunner, tmp_path: Path) -> None:
    clients = _make_smv_clients(mocker, 2)
    mocker.patch('paramiko.SSHClient', side_effect=clients)
    mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(
        smv_main, ['--no-ssh-config', '-J', 'bastion.example.com',
                   str(tmp_src), 'host:dst'])
    assert result.exit_code == 0, result.output
    jump_client, target_client = clients
    args, _ = jump_client.connect.call_args
    assert args[:3] == ('bastion.example.com', 22, None)
    chan = jump_client.get_transport.return_value.open_channel
    chan.assert_called_once_with('direct-tcpip', ('host', 22), ('', 0))
    target_args, target_kwargs = target_client.connect.call_args
    assert target_args[:3] == ('host', 22, None)
    assert target_kwargs['sock'] is chan.return_value


def test_smv_main_j_multi_hop_chain(mocker: MockerFixture, runner: CliRunner,
                                    tmp_path: Path) -> None:
    clients = _make_smv_clients(mocker, 3)
    mocker.patch('paramiko.SSHClient', side_effect=clients)
    mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main, [
        '--no-ssh-config', '-J', 'alice@j1.example.com:2200,j2.example.com',
        str(tmp_src), 'target:dst'
    ])
    assert result.exit_code == 0, result.output
    j1, j2, target = clients
    assert j1.connect.call_args.args[:3] == ('j1.example.com', 2200, 'alice')
    j1.get_transport.return_value.open_channel.assert_called_once_with(
        'direct-tcpip', ('j2.example.com', 22), ('', 0))
    assert j2.connect.call_args.args[:3] == ('j2.example.com', 22, None)
    assert j2.connect.call_args.kwargs[
        'sock'] is j1.get_transport.return_value.open_channel.return_value
    j2.get_transport.return_value.open_channel.assert_called_once_with(
        'direct-tcpip', ('target', 22), ('', 0))
    assert target.connect.call_args.kwargs[
        'sock'] is j2.get_transport.return_value.open_channel.return_value


def test_smv_main_j_skips_empty_entries(mocker: MockerFixture, runner: CliRunner,
                                        tmp_path: Path) -> None:
    clients = _make_smv_clients(mocker, 2)
    mocker.patch('paramiko.SSHClient', side_effect=clients)
    mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main,
                           ['--no-ssh-config', '-J', ',bastion,,',
                            str(tmp_src), 'host:dst'])
    assert result.exit_code == 0, result.output
    jump_client, _ = clients
    assert jump_client.connect.call_args.args[:3] == ('bastion', 22, None)


def test_smv_main_j_invalid_port_rejected(mocker: MockerFixture, runner: CliRunner,
                                          tmp_path: Path) -> None:
    [mock_client] = _make_smv_clients(mocker, 1)
    mocker.patch('paramiko.SSHClient', return_value=mock_client)
    mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main,
                           ['--no-ssh-config', '-J', 'host:xyz',
                            str(tmp_src), 'target:dst'])
    assert result.exit_code != 0
    assert 'invalid jump port' in result.output


def test_smv_main_o_proxyjump_used_when_no_explicit_j(mocker: MockerFixture, runner: CliRunner,
                                                      tmp_path: Path) -> None:
    clients = _make_smv_clients(mocker, 2)
    mocker.patch('paramiko.SSHClient', side_effect=clients)
    mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(
        smv_main, ['--no-ssh-config', '-o', 'ProxyJump=bastion.via-o',
                   str(tmp_src), 'host:dst'])
    assert result.exit_code == 0, result.output
    jump_client, _ = clients
    assert jump_client.connect.call_args.args[:3] == ('bastion.via-o', 22, None)


def test_smv_main_explicit_j_beats_o_proxyjump(mocker: MockerFixture, runner: CliRunner,
                                               tmp_path: Path) -> None:
    clients = _make_smv_clients(mocker, 2)
    mocker.patch('paramiko.SSHClient', side_effect=clients)
    mocker.patch('deltona.commands.admin.secure_move_path')
    tmp_src = tmp_path / 'src'
    tmp_src.touch()

    result = runner.invoke(smv_main, [
        '--no-ssh-config', '-J', 'explicit.jump', '-o', 'ProxyJump=loser.jump',
        str(tmp_src), 'host:dst'
    ])
    assert result.exit_code == 0, result.output
    jump_client, _ = clients
    assert jump_client.connect.call_args.args[:3] == ('explicit.jump', 22, None)


def test_rclone_bisyncd_main_generate_service(mocker: MockerFixture, runner: CliRunner,
                                              tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.shutil.which', return_value='/usr/bin/rclone-bisyncd')
    mocker.patch('deltona.commands.admin.rclone_config_path', return_value=tmp_path / 'none.conf')
    mock_watch = mocker.patch('deltona.commands.admin.watch_and_sync')
    local = tmp_path / 'not-yet'

    # LOCAL only has to exist when the daemon runs.
    result = runner.invoke(rclone_bisyncd_main,
                           ['--generate-service', '-k', 'systemd-user',
                            str(local)])
    assert result.exit_code == 0, result.output
    assert f'ExecStart=/usr/bin/rclone-bisyncd {local} gdrive:not-yet' in result.output
    assert 'KillSignal=SIGINT' in result.output
    assert 'TimeoutStopSec=90' in result.output
    assert f'Description=Bidirectional rclone sync of {local} with gdrive:not-yet.' in result.output
    assert 'LoadCredentialEncrypted' not in result.output
    mock_watch.assert_not_called()


def test_rclone_bisyncd_main_install_service(mocker: MockerFixture, runner: CliRunner,
                                             tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.shutil.which', return_value='/usr/bin/rclone-bisyncd')
    mocker.patch('deltona.commands.admin.rclone_config_path', return_value=tmp_path / 'none.conf')
    mock_encrypt = mocker.patch('deltona.commands.service_flags.encrypt_credential')
    mock_install = mocker.patch('deltona.commands.service_flags.install_service',
                                return_value=tmp_path / 'x.service')

    result = runner.invoke(rclone_bisyncd_main, [
        str(tmp_path), 'gdrive:Docs', '-k', 'systemd-user', '-a', '--transfers=8',
        '--install-service'
    ])
    assert result.exit_code == 0, result.output
    assert mock_install.call_args.args[1] == default_service_name(tmp_path)
    command = mock_install.call_args.args[2]
    assert command[:3] == ['/usr/bin/rclone-bisyncd', str(tmp_path.resolve()), 'gdrive:Docs']
    assert '--dedupe-mode' in command
    assert command[-2:] == ['--rclone-arg', '--transfers=8']
    assert mock_install.call_args.kwargs['enable'] is True
    assert mock_install.call_args.kwargs['extra_service_lines'] == ('KillSignal=SIGINT',
                                                                    'TimeoutStopSec=90')
    # An unencrypted configuration does not need a password.
    assert 'credentials' not in mock_install.call_args.kwargs
    mock_encrypt.assert_not_called()


@pytest.mark.parametrize(('args', 'expected'),
                         [(['-r', 'work'], 'work:{name}'),
                          (['other:Explicit', '-r', 'work'], 'other:Explicit')])
def test_rclone_bisyncd_main_install_service_remote(mocker: MockerFixture, runner: CliRunner,
                                                    tmp_path: Path, args: list[str],
                                                    expected: str) -> None:
    mocker.patch('deltona.commands.admin.rclone_config_path', return_value=tmp_path / 'none.conf')
    mock_install = mocker.patch('deltona.commands.service_flags.install_service',
                                return_value=tmp_path / 'x.service')

    result = runner.invoke(rclone_bisyncd_main,
                           [str(tmp_path), *args, '-k', 'systemd-user', '--install-service'])
    assert result.exit_code == 0, result.output
    assert mock_install.call_args.args[2][2] == expected.format(name=tmp_path.resolve().name)


def test_rclone_bisyncd_main_install_service_no_enable(mocker: MockerFixture, runner: CliRunner,
                                                       tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.shutil.which', return_value=None)
    mocker.patch('deltona.commands.admin.rclone_config_path', return_value=tmp_path / 'none.conf')
    mock_install = mocker.patch('deltona.commands.service_flags.install_service',
                                return_value=tmp_path / 'x.service')

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path), '--no-enable', '--install-service'])
    assert result.exit_code == 0, result.output
    assert mock_install.call_args.args[2][0] == 'rclone-bisyncd'
    assert mock_install.call_args.kwargs['enable'] is False


def test_rclone_bisyncd_main_install_service_fails(mocker: MockerFixture, runner: CliRunner,
                                                   tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.rclone_config_path', return_value=tmp_path / 'none.conf')
    mocker.patch('deltona.commands.service_flags.install_service',
                 side_effect=sp.CalledProcessError(1, ('systemctl', 'enable', 'x')))

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path), '--install-service'])
    assert result.exit_code == 1
    assert '`systemctl enable x` exited with status 1.' in result.output


def test_rclone_bisyncd_main_install_service_rclone_config(mocker: MockerFixture,
                                                           monkeypatch: pytest.MonkeyPatch,
                                                           runner: CliRunner,
                                                           tmp_path: Path) -> None:
    monkeypatch.setenv('RCLONE_CONFIG', 'a-placeholder')
    mock_install = mocker.patch('deltona.commands.service_flags.install_service',
                                return_value=tmp_path / 'x.service')
    config = tmp_path / 'rclone.conf'

    result = runner.invoke(
        rclone_bisyncd_main,
        [str(tmp_path), '-k', 'systemd-user', '--rclone-config',
         str(config), '--install-service'])
    assert result.exit_code == 0, result.output
    # The daemon the service starts is pointed at the same file.
    assert mock_install.call_args.args[2][-2:] == ['--rclone-config', str(config.resolve())]
    # Installing does not run the daemon.
    assert os.environ['RCLONE_CONFIG'] == 'a-placeholder'


def test_rclone_bisyncd_main_install_service_encrypted_config(mocker: MockerFixture,
                                                              runner: CliRunner,
                                                              tmp_path: Path) -> None:
    mocker.patch('deltona.services._SYSTEM_CREDSTORE_PATH', tmp_path / 'credstore')
    mocker.patch('keyring.get_password', return_value='pw')
    mock_encrypt = mocker.patch('deltona.commands.service_flags.encrypt_credential')
    mock_install = mocker.patch('deltona.commands.service_flags.install_service',
                                return_value=tmp_path / 'x.service')
    config = tmp_path / 'rclone.conf'
    config.write_text('RCLONE_ENCRYPT_V0:\nabc\n', encoding='utf-8')
    name = default_service_name(tmp_path)

    result = runner.invoke(rclone_bisyncd_main, [
        str(tmp_path), '-k', 'systemd-system', '--service-user', 'svc', '--rclone-config',
        str(config), '--install-service'
    ])
    assert result.exit_code == 0, result.output
    assert mock_encrypt.call_args.args[:2] == ('systemd-system', f'{name}.keyring')
    assert json.loads(mock_encrypt.call_args.args[2]) == {'rclone': {'config': 'pw'}}
    assert mock_encrypt.call_args.kwargs == {'name': 'keyring'}
    assert mock_install.call_args.kwargs['credentials'] == {
        'keyring': tmp_path / 'credstore' / f'{name}.keyring'
    }
    assert mock_install.call_args.kwargs['user'] == 'svc'


def test_rclone_bisyncd_main_service_user_config(mocker: MockerFixture, runner: CliRunner,
                                                 tmp_path: Path) -> None:
    mock_encrypted = mocker.patch('deltona.commands.admin.config_is_encrypted', return_value=False)
    user = getpass.getuser()
    expected = Path(f'~{user}').expanduser() / '.config' / 'rclone' / 'rclone.conf'

    result = runner.invoke(
        rclone_bisyncd_main,
        [str(tmp_path), '-k', 'systemd-system', '--service-user', user, '--generate-service'])
    assert result.exit_code == 0, result.output
    # The account writing the service is not the one whose configuration the service reads.
    assert f'--rclone-config {expected}' in result.output
    mock_encrypted.assert_called_once_with(expected)


def test_rclone_bisyncd_main_missing_local(mocker: MockerFixture, runner: CliRunner,
                                           tmp_path: Path) -> None:
    mock_instance = mocker.patch('deltona.commands.admin.single_instance')

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path / 'gone')])
    assert result.exit_code == 2
    assert f'Directory {tmp_path / "gone"} does not exist.' in result.output
    mock_instance.assert_not_called()


def test_rclone_bisyncd_main_uses_the_keyring_password(mocker: MockerFixture,
                                                       monkeypatch: pytest.MonkeyPatch,
                                                       runner: CliRunner, tmp_path: Path) -> None:
    monkeypatch.delenv('RCLONE_CONFIG_PASS', raising=False)
    monkeypatch.delenv('RCLONE_PASSWORD_COMMAND', raising=False)
    mocker.patch('keyring.get_password', return_value='pw')
    mocker.patch('deltona.commands.admin.single_instance')
    mocker.patch('deltona.commands.admin.watch_and_sync')

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert os.environ['RCLONE_CONFIG_PASS'] == 'pw'


def test_rclone_bisyncd_main_rclone_config(mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch,
                                           runner: CliRunner, tmp_path: Path) -> None:
    monkeypatch.setenv('RCLONE_CONFIG', 'a-placeholder')
    mocker.patch('deltona.commands.admin.single_instance')
    mocker.patch('deltona.commands.admin.watch_and_sync')
    config = tmp_path / 'rclone.conf'

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path), '--rclone-config', str(config)])
    assert result.exit_code == 0, result.output
    # rclone reads this too, so every rclone the daemon starts uses the same file.
    assert os.environ['RCLONE_CONFIG'] == str(config.resolve())


def test_rclone_bisyncd_main_watches(mocker: MockerFixture, runner: CliRunner,
                                     tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.single_instance')
    mock_watch = mocker.patch('deltona.commands.admin.watch_and_sync')

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert mock_watch.call_args.args[1] == f'gdrive:{tmp_path.resolve().name}'


def test_rclone_bisyncd_main_remote_name(mocker: MockerFixture, runner: CliRunner,
                                         tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.single_instance')
    mock_watch = mocker.patch('deltona.commands.admin.watch_and_sync')

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path), '-r', 'work'])
    assert result.exit_code == 0, result.output
    assert mock_watch.call_args.args[1] == f'work:{tmp_path.resolve().name}'


def test_rclone_bisyncd_main_remote_wins_over_name(mocker: MockerFixture, runner: CliRunner,
                                                   tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.single_instance')
    mock_watch = mocker.patch('deltona.commands.admin.watch_and_sync')

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path), 'other:Explicit', '-r', 'work'])
    assert result.exit_code == 0, result.output
    assert mock_watch.call_args.args[1] == 'other:Explicit'


def test_rclone_bisyncd_main_once(mocker: MockerFixture, runner: CliRunner, tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.single_instance')
    mocker.patch('deltona.commands.admin.dedupe')
    mock_sync = mocker.patch('deltona.commands.admin.sync_once')
    mock_watch = mocker.patch('deltona.commands.admin.watch_and_sync')

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path), 'gdrive:D', '--once'])
    assert result.exit_code == 0, result.output
    mock_sync.assert_called_once_with(tmp_path, 'gdrive:D', ())
    mock_watch.assert_not_called()


def test_rclone_bisyncd_main_once_dedupes(mocker: MockerFixture, runner: CliRunner,
                                          tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.single_instance')
    mocker.patch('deltona.commands.admin.sync_once')
    mock_dedupe = mocker.patch('deltona.commands.admin.dedupe')

    result = runner.invoke(rclone_bisyncd_main,
                           [str(tmp_path), 'gdrive:D', '--once', '--dedupe-mode', 'largest'])
    assert result.exit_code == 0, result.output
    mock_dedupe.assert_called_once_with('gdrive:D', 'largest')


def test_rclone_bisyncd_main_once_dedupe_disabled(mocker: MockerFixture, runner: CliRunner,
                                                  tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.single_instance')
    mocker.patch('deltona.commands.admin.sync_once')
    mock_dedupe = mocker.patch('deltona.commands.admin.dedupe')

    result = runner.invoke(rclone_bisyncd_main,
                           [str(tmp_path), 'gdrive:D', '--once', '--dedupe-interval', '0'])
    assert result.exit_code == 0, result.output
    mock_dedupe.assert_not_called()


def test_rclone_bisyncd_main_passes_dedupe_options(mocker: MockerFixture, runner: CliRunner,
                                                   tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.single_instance')
    mock_watch = mocker.patch('deltona.commands.admin.watch_and_sync')

    result = runner.invoke(rclone_bisyncd_main,
                           [str(tmp_path), '--dedupe-interval', '60', '--dedupe-mode', 'oldest'])
    assert result.exit_code == 0, result.output
    assert mock_watch.call_args.kwargs['dedupe_interval'] == 60
    assert mock_watch.call_args.kwargs['dedupe_mode'] == 'oldest'


def test_rclone_bisyncd_main_passes_max_syncs(mocker: MockerFixture, runner: CliRunner,
                                              tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.single_instance')
    mock_watch = mocker.patch('deltona.commands.admin.watch_and_sync')

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path), '--max-syncs-per-minute', '3'])
    assert result.exit_code == 0, result.output
    assert mock_watch.call_args.kwargs['max_syncs_per_minute'] == 3


def test_rclone_bisyncd_main_resync(mocker: MockerFixture, runner: CliRunner,
                                    tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.single_instance')
    mock_bisync = mocker.patch('deltona.commands.admin.bisync')

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path), 'gdrive:D', '--resync'])
    assert result.exit_code == 0, result.output
    assert mock_bisync.call_args.kwargs['resync'] is True


def test_rclone_bisyncd_main_already_running(mocker: MockerFixture, runner: CliRunner,
                                             tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.single_instance',
                 side_effect=AlreadyRunning('Already syncing.'))

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path)])
    assert result.exit_code == 1
    assert 'Already syncing.' in result.output


def test_rclone_bisyncd_main_rclone_fails(mocker: MockerFixture, runner: CliRunner,
                                          tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.single_instance')
    mocker.patch('deltona.commands.admin.watch_and_sync',
                 side_effect=sp.CalledProcessError(7, 'rclone'))

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path)])
    assert result.exit_code == 1
    assert 'status 7' in result.output


def test_rclone_bisyncd_main_rclone_missing(mocker: MockerFixture, runner: CliRunner,
                                            tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.single_instance')
    mocker.patch('deltona.commands.admin.watch_and_sync',
                 side_effect=FileNotFoundError(2, 'No such file or directory', 'rclone'))

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path)])
    assert result.exit_code == 1
    assert 'rclone is not installed.' in result.output


def test_rclone_bisyncd_main_logs_to_syslog(mocker: MockerFixture, runner: CliRunner,
                                            tmp_path: Path) -> None:
    socket_path = tmp_path / 'log'
    socket_path.touch()
    mocker.patch('deltona.commands.admin.SYSLOG_SOCKETS',
                 (str(tmp_path / 'gone'), str(socket_path)))
    mocker.patch('deltona.commands.admin.single_instance')
    mocker.patch('deltona.commands.admin.watch_and_sync')
    mock_setup = mocker.patch('deltona.commands.admin.setup_logging')

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path)])
    assert result.exit_code == 0, result.output
    handler = mock_setup.call_args.kwargs['handlers']['syslog']
    assert handler['address'] == str(socket_path)
    assert handler['class'] == 'logging.handlers.SysLogHandler'
    assert handler['level'] == 'WARNING'
    assert mock_setup.call_args.kwargs['root']['handlers'] == ('console', 'syslog')


@pytest.mark.parametrize('debug', [[], ['--debug']])
def test_rclone_bisyncd_main_syslog_level_ignores_debug(mocker: MockerFixture, runner: CliRunner,
                                                        tmp_path: Path, debug: list[str]) -> None:
    socket_path = tmp_path / 'log'
    socket_path.touch()
    mocker.patch('deltona.commands.admin.SYSLOG_SOCKETS', (str(socket_path),))
    mocker.patch('deltona.commands.admin.single_instance')
    mocker.patch('deltona.commands.admin.watch_and_sync')
    mock_setup = mocker.patch('deltona.commands.admin.setup_logging')

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path), *debug])
    assert result.exit_code == 0, result.output
    assert mock_setup.call_args.kwargs['handlers']['syslog']['level'] == 'WARNING'


def test_rclone_bisyncd_main_without_syslog_socket(mocker: MockerFixture, runner: CliRunner,
                                                   tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.SYSLOG_SOCKETS', (str(tmp_path / 'gone'),))
    mocker.patch('deltona.commands.admin.single_instance')
    mocker.patch('deltona.commands.admin.watch_and_sync')
    mock_setup = mocker.patch('deltona.commands.admin.setup_logging')

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert mock_setup.call_args.kwargs['handlers'] == {}
    assert mock_setup.call_args.kwargs['root']['handlers'] == ('console',)


def test_rclone_bisyncd_main_bad_credentials(mocker: MockerFixture, runner: CliRunner,
                                             tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.single_instance')
    mocker.patch('deltona.commands.admin.watch_and_sync',
                 side_effect=InvalidCredentials('rclone cannot authorise `gdrive`: no token.'))

    result = runner.invoke(rclone_bisyncd_main, [str(tmp_path)])
    assert result.exit_code == 1
    assert 'rclone cannot authorise `gdrive`: no token.' in result.output


def test_rclone_bisyncd_main_uninstall_service(mocker: MockerFixture, runner: CliRunner,
                                               tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.rclone_config_path', return_value=tmp_path / 'none.conf')
    mock_uninstall = mocker.patch('deltona.commands.service_flags.uninstall_service',
                                  return_value=tmp_path / 'x.service')

    # LOCAL does not have to exist to remove its service.
    result = runner.invoke(
        rclone_bisyncd_main,
        [str(tmp_path / 'gone'), '-k', 'systemd-user', '--name', 'custom', '--uninstall-service'])
    assert result.exit_code == 0, result.output
    assert mock_uninstall.call_args.args == ('systemd-user', 'custom')
    assert f'Removed {tmp_path / "x.service"}.' in result.output


def test_rclone_download_main(mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch,
                              runner: CliRunner, tmp_path: Path) -> None:
    monkeypatch.setenv('RCLONE_CONFIG', 'a-placeholder')
    monkeypatch.delenv('RCLONE_CONFIG_PASS', raising=False)
    monkeypatch.delenv('RCLONE_PASSWORD_COMMAND', raising=False)
    mocker.patch('keyring.get_password', return_value='pw')
    mock_download = mocker.patch('deltona.commands.admin.download')
    config = tmp_path / 'rclone.conf'

    result = runner.invoke(
        rclone_download_main,
        ['gdrive:X',
         str(tmp_path / 'd'), '-a', '--fast-list', '--rclone-config',
         str(config)])
    assert result.exit_code == 0, result.output
    mock_download.assert_called_once_with('gdrive:X', tmp_path / 'd', ('--fast-list',))
    assert os.environ['RCLONE_CONFIG'] == str(config.resolve())
    assert os.environ['RCLONE_CONFIG_PASS'] == 'pw'


@pytest.mark.parametrize(('error', 'expected'), [
    (sp.CalledProcessError(3, 'rclone'), 'rclone exited with status 3.'),
    (FileNotFoundError(2, 'No such file or directory', 'rclone'), 'rclone is not installed.'),
])
def test_rclone_download_main_errors(mocker: MockerFixture, runner: CliRunner, tmp_path: Path,
                                     error: Exception, expected: str) -> None:
    mocker.patch('deltona.commands.admin.download', side_effect=error)

    result = runner.invoke(rclone_download_main, ['gdrive:X', str(tmp_path)])
    assert result.exit_code == 1
    assert expected in result.output


def test_rclone_download_main_generate_service(mocker: MockerFixture, runner: CliRunner,
                                               tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.shutil.which', return_value='/usr/bin/rclone-download')
    mock_download = mocker.patch('deltona.commands.admin.download')
    config = tmp_path / 'conf' / 'rclone.conf'
    local = tmp_path / 'd'

    result = runner.invoke(rclone_download_main, [
        '--generate-service', '-k', 'systemd-system', '--service-user', 'svc', 'gdrive:X',
        str(local), '--rclone-config',
        str(config), '-a', '--fast-list', '--interval', '60'
    ])
    assert result.exit_code == 0, result.output
    assert (f'ExecStart=/usr/bin/rclone-download gdrive:X {local} --rclone-config {config} '
            '--rclone-arg --fast-list') in result.output
    assert 'Type=oneshot' in result.output
    assert 'User=svc' in result.output
    assert 'ProtectSystem=strict' in result.output
    assert f'ReadWritePaths="{local}"' in result.output
    assert f'ReadWritePaths="{config.parent}"' in result.output
    assert 'CacheDirectory=rclone-download-d' in result.output
    assert 'Environment="RCLONE_CACHE_DIR=%C/rclone-download-d"' in result.output
    assert 'RCLONE_PASSWORD_COMMAND' not in result.output
    assert 'LoadCredentialEncrypted' not in result.output
    assert '# /etc/systemd/system/rclone-download-d.timer' in result.output
    assert 'OnUnitActiveSec=60s' in result.output
    mock_download.assert_not_called()


def test_rclone_download_main_install_service_encrypted_config(mocker: MockerFixture,
                                                               runner: CliRunner,
                                                               tmp_path: Path) -> None:
    mocker.patch('deltona.services.Path.home', return_value=tmp_path)
    mocker.patch('keyring.get_password', return_value='pw')
    mock_encrypt = mocker.patch('deltona.commands.service_flags.encrypt_credential')
    mock_install = mocker.patch('deltona.commands.service_flags.install_service',
                                return_value=tmp_path / 'x.service')
    config = tmp_path / 'rclone.conf'
    config.write_text('RCLONE_ENCRYPT_V0:\nabc\n', encoding='utf-8')

    result = runner.invoke(rclone_download_main, [
        'gdrive:X',
        str(tmp_path / 'd'), '--rclone-config',
        str(config), '-k', 'systemd-user', '--name', 'dl', '--install-service'
    ])
    assert result.exit_code == 0, result.output
    # A plain credential does not require keyrings-systemd-creds in the service.
    mock_encrypt.assert_called_once_with('systemd-user',
                                         'dl.rclone-pass',
                                         b'pw',
                                         name='rclone-pass')
    kwargs = mock_install.call_args.kwargs
    assert kwargs['environment'] == {
        'RCLONE_CACHE_DIR': '%C/dl',
        'RCLONE_PASSWORD_COMMAND': 'cat %d/rclone-pass'
    }
    assert kwargs['credentials'] == {
        'rclone-pass': tmp_path / '.config' / 'credstore.encrypted' / 'dl.rclone-pass'
    }
    assert kwargs['interval'] == 3600
    assert kwargs['harden'] is True


def test_rclone_download_main_install_service_default_config(mocker: MockerFixture,
                                                             runner: CliRunner,
                                                             tmp_path: Path) -> None:
    mocker.patch('deltona.commands.admin.shutil.which', return_value=None)
    mocker.patch('deltona.commands.admin.rclone_config_path', return_value=tmp_path / 'none.conf')
    mock_encrypt = mocker.patch('deltona.commands.service_flags.encrypt_credential')
    mock_install = mocker.patch('deltona.commands.service_flags.install_service',
                                return_value=tmp_path / 'x.service')
    local = tmp_path / 'd'

    result = runner.invoke(rclone_download_main,
                           ['--install-service', '-k', 'systemd-user', 'gdrive:X',
                            str(local)])
    assert result.exit_code == 0, result.output
    assert mock_install.call_args.args[1:] == ('rclone-download-d', [
        'rclone-download', 'gdrive:X', str(local)
    ])
    assert mock_install.call_args.kwargs['read_write_paths'] == (local,)
    assert mock_install.call_args.kwargs['environment'] == {
        'RCLONE_CACHE_DIR': '%C/rclone-download-d'
    }
    mock_encrypt.assert_not_called()


@pytest.mark.parametrize(('args', 'message'), [
    (['-k', 'systemd-system'], 'A systemd-system service requires --service-user.'),
    (['-k', 'systemd-system', '--service-user', 'no-such-account-deltona'
      ], 'Account no-such-account-deltona does not exist.'),
    (['--interval', '0'], "Invalid value for '--interval'"),
])
def test_rclone_download_main_generate_service_invalid(mocker: MockerFixture, runner: CliRunner,
                                                       tmp_path: Path, args: list[str],
                                                       message: str) -> None:
    mocker.patch('deltona.commands.admin.rclone_config_path', return_value=tmp_path / 'none')
    result = runner.invoke(rclone_download_main,
                           ['--generate-service', 'gdrive:X',
                            str(tmp_path / 'd'), *args])
    assert result.exit_code == 2
    assert message in result.output


def test_rclone_download_main_generate_service_launchd(mocker: MockerFixture, runner: CliRunner,
                                                       tmp_path: Path) -> None:
    mocker.patch('keyring.get_password', return_value='pw')
    config = tmp_path / 'rclone.conf'
    config.write_text('RCLONE_ENCRYPT_V0:\nabc\n', encoding='utf-8')

    result = runner.invoke(rclone_download_main, [
        'gdrive:X',
        str(tmp_path / 'd'), '--rclone-config',
        str(config), '-k', 'launchd', '--generate-service'
    ])
    assert result.exit_code == 0, result.output
    parsed: dict[str, Any] = plistlib.loads(result.output.encode())
    # launchd jobs read the password from the keychain themselves.
    assert set(parsed['EnvironmentVariables']) == {'PATH'}
    assert parsed['StartInterval'] == 3600
    assert 'KeepAlive' not in parsed


def test_rclone_drive_changes_main_table(mocker: MockerFixture, runner: CliRunner) -> None:
    mocker.patch('deltona.commands.admin.recent_changes',
                 return_value=[{
                     'createdTime': '2026-09-05T10:00:00.000Z',
                     'lastModifyingUser': {
                         'displayName': 'Ann'
                     },
                     'modifiedTime': '2026-09-06T11:30:00.000Z',
                     'name': 'report.txt',
                     'size': '2048'
                 }])

    result = runner.invoke(rclone_drive_changes_main, [])
    assert result.exit_code == 0, result.output
    assert 'report.txt' in result.output
    assert 'modified' in result.output
    assert 'Ann' in result.output


@pytest.mark.parametrize(('file', 'expected'), [
    ({
        'modifiedTime': '2026-09-06T11:00:00.000Z',
        'trashed': True
    }, 'trashed'),
    ({
        'createdTime': '2026-09-06T11:00:00.000Z',
        'modifiedTime': '2026-09-06T11:00:00.000Z'
    }, 'created'),
    ({
        'createdTime': '2026-09-05T11:00:00.000Z',
        'modifiedTime': '2026-09-06T11:00:00.000Z'
    }, 'modified'),
    ({}, 'created'),
])
def test_rclone_drive_changes_main_action(mocker: MockerFixture, runner: CliRunner,
                                          file: dict[str, Any], expected: str) -> None:
    mocker.patch('deltona.commands.admin.recent_changes', return_value=[file])

    result = runner.invoke(rclone_drive_changes_main, [])
    assert result.exit_code == 0, result.output
    assert expected in result.output


def test_rclone_drive_changes_main_json(mocker: MockerFixture, runner: CliRunner) -> None:
    files = [{'id': '1', 'name': 'a.txt'}]
    mocker.patch('deltona.commands.admin.recent_changes', return_value=files)

    result = runner.invoke(rclone_drive_changes_main, ['--json'])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == files


def test_rclone_drive_changes_main_nothing(mocker: MockerFixture, runner: CliRunner) -> None:
    mocker.patch('deltona.commands.admin.recent_changes', return_value=[])

    result = runner.invoke(rclone_drive_changes_main, [])
    assert result.exit_code == 0, result.output
    assert 'Nothing changed.' in result.output


def test_rclone_drive_changes_main_times(mocker: MockerFixture, runner: CliRunner) -> None:
    mock_recent = mocker.patch('deltona.commands.admin.recent_changes', return_value=[])

    result = runner.invoke(rclone_drive_changes_main,
                           ['--since', '2h', '--until', '2026-09-01T00:00:00+00:00'])
    assert result.exit_code == 0, result.output
    start, end = mock_recent.call_args.args[1:3]
    assert (datetime.now(UTC) - start).total_seconds() == pytest.approx(7200, abs=60)
    assert end == datetime(2026, 9, 1, tzinfo=UTC)


@pytest.mark.parametrize('value', ['2026-09-01T08:00', '2026-09-06T11:30:00.000Z'])
def test_rclone_drive_changes_main_timestamp(mocker: MockerFixture, runner: CliRunner,
                                             value: str) -> None:
    mock_recent = mocker.patch('deltona.commands.admin.recent_changes', return_value=[])

    result = runner.invoke(rclone_drive_changes_main, ['--since', value])
    assert result.exit_code == 0, result.output
    # One given without a zone is read as a time on this machine; the trailing Z Google prints is
    # accepted, so a stamp out of --json can be passed straight back in.
    assert mock_recent.call_args.args[1].tzinfo is not None


@pytest.mark.parametrize('option', ['--since', '--until'])
def test_rclone_drive_changes_main_bad_time(runner: CliRunner, option: str) -> None:
    result = runner.invoke(rclone_drive_changes_main, [option, 'yesterday'])
    # Click reports a bad parameter value as a usage error.
    assert result.exit_code == 2
    assert 'is not a duration or a timestamp' in result.output
    assert option in result.output


@pytest.mark.parametrize(('error', 'expected'), [
    (InvalidCredentials('rclone has no stored credentials'), 'no stored credentials'),
    (sp.CalledProcessError(3, 'rclone'), 'rclone exited with status 3.'),
    (FileNotFoundError(2, 'No such file or directory', 'rclone'), 'rclone is not installed.'),
    (OSError('name or service not known'), 'Google Drive could not be reached'),
])
def test_rclone_drive_changes_main_errors(mocker: MockerFixture, runner: CliRunner,
                                          error: Exception, expected: str) -> None:
    mocker.patch('deltona.commands.admin.recent_changes', side_effect=error)

    result = runner.invoke(rclone_drive_changes_main, [])
    assert result.exit_code == 1
    assert expected in result.output


def test_rclone_drive_changes_main_options(mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch,
                                           runner: CliRunner, tmp_path: Path) -> None:
    monkeypatch.setenv('RCLONE_CONFIG', 'a-placeholder')
    mock_recent = mocker.patch('deltona.commands.admin.recent_changes', return_value=[])
    config = tmp_path / 'rclone.conf'

    result = runner.invoke(
        rclone_drive_changes_main,
        ['gdrive:X', '--access-token', 'tok', '--rclone-config',
         str(config), '-n', '5'])
    assert result.exit_code == 0, result.output
    assert os.environ['RCLONE_CONFIG'] == str(config.resolve())
    assert mock_recent.call_args.args[0] == 'gdrive:X'
    assert mock_recent.call_args.args[3] == 5
    assert mock_recent.call_args.args[4] == 'tok'
