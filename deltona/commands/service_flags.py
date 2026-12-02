"""Options that generate, install, and uninstall the service a command runs as."""

from __future__ import annotations

from contextlib import suppress
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, get_args
import json
import subprocess as sp

from bascom import setup_logging
import click

from deltona.services import (
    DEFAULT_DESCRIPTION,
    ServiceKind,
    credential_path,
    default_service_kind,
    encrypt_credential,
    generate_service,
    generate_timer,
    install_service,
    service_path,
    timer_path,
    uninstall_service,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from deltona.typing import ServiceOptions

__all__ = ('ServicePlan', 'ServiceSettings', 'keyring_credential', 'keyring_secret',
           'service_flags')

_META = 'deltona.service_flags'


class ServiceSettings(NamedTuple):
    """Where and how the service is installed, from the command line."""

    kind: ServiceKind
    """Kind of service manager."""
    name: str | None
    """Service name given on the command line."""
    no_enable: bool
    """Write the definition without starting the service."""
    service_user: str | None
    """Account a ``systemd-system`` service runs as."""


class ServicePlan(NamedTuple):
    """The service a command runs as."""

    command: Sequence[str]
    """Command the service runs."""
    name: str
    """Service name."""
    options: ServiceOptions
    """How the service runs."""
    secrets: Mapping[str, Callable[[], bytes]] = {}
    """
    Plaintext of each systemd credential the service loads, keyed on credential name.

    Each is only read when installing a systemd service.
    """


def keyring_secret(service: str, username: str, prompt: str) -> str:
    """
    Get a secret from the keyring, prompting for it when the keyring has none.

    Parameters
    ----------
    service : str
        Keyring service.
    username : str
        Keyring username.
    prompt : str
        Text shown when prompting.

    Returns
    -------
    str
        The secret.
    """
    import keyring  # ruff: ignore[import-outside-top-level]
    import keyring.errors  # ruff: ignore[import-outside-top-level]

    with suppress(keyring.errors.KeyringError):
        if secret := keyring.get_password(service, username):
            return secret
    return str(click.prompt(prompt, hide_input=True))


def keyring_credential(secrets: Mapping[str, Mapping[str, Callable[[], str]]]) -> bytes:
    """
    Build the plaintext of the credential the ``keyrings-systemd-creds`` keyring backend reads.

    Parameters
    ----------
    secrets : Mapping[str, Mapping[str, Callable[[], str]]]
        Functions returning each secret, keyed on keyring service, then on username.

    Returns
    -------
    bytes
        JSON shaped ``{service: {username: secret}}``.
    """
    return json.dumps(
        {
            service: {
                username: read()
                for username, read in by_username.items()
            }
            for service, by_username in secrets.items()
        },
        sort_keys=True).encode()


def _settings(ctx: click.Context) -> ServiceSettings:
    given = ctx.meta.get(_META, {})
    return ServiceSettings(kind=given.get('kind') or default_service_kind(),
                           name=given.get('name'),
                           no_enable=given.get('no_enable', False),
                           service_user=given.get('service_user'))


def _collect(ctx: click.Context, param: click.Parameter, value: Any) -> Any:
    ctx.meta.setdefault(_META, {})[str(param.name)] = value
    return value


def _with_credentials(kind: ServiceKind, plan: ServicePlan) -> ServiceOptions:
    if kind == 'launchd' or not plan.secrets:
        return plan.options
    return {
        **plan.options, 'credentials': {
            **plan.options.get('credentials', {}),
            **{
                name: credential_path(kind, f'{plan.name}.{name}')
                for name in plan.secrets
            }
        }
    }


def _generate(kind: ServiceKind, plan: ServicePlan) -> None:
    options = _with_credentials(kind, plan)
    text = generate_service(kind, plan.name, plan.command, **options)
    if kind == 'launchd':
        click.echo(text, nl=False)
        return
    click.echo(f'# {service_path(kind, plan.name)}\n{text}', nl=False)
    if (interval := options.get('interval')) and (timer := timer_path(kind, plan.name)):
        description = options.get('description', DEFAULT_DESCRIPTION)
        click.echo(f'\n# {timer}\n{generate_timer(plan.name, interval, description=description)}',
                   nl=False)


def _install(kind: ServiceKind, plan: ServicePlan, settings: ServiceSettings) -> None:
    if kind != 'launchd':
        for name, read in plan.secrets.items():
            encrypt_credential(kind, f'{plan.name}.{name}', read(), name=name)
    path = install_service(kind,
                           plan.name,
                           plan.command,
                           enable=not settings.no_enable,
                           **_with_credentials(kind, plan))
    click.echo(f'Installed {path}.')


def _uninstall(kind: ServiceKind, plan: ServicePlan) -> None:
    if (removed := uninstall_service(kind, plan.name)) is None:
        click.echo(f'The {kind} service {plan.name} does not exist.', err=True)
        raise click.exceptions.Exit(1)
    if kind != 'launchd':
        # Every credential of the service is removed, including one the current plan no longer
        # loads.
        credentials = credential_path(kind, plan.name).parent
        for path in credentials.glob(f'{plan.name}.*'):
            path.unlink(missing_ok=True)
    click.echo(f'Removed {removed}.')


def _run(action: Literal['generate', 'install', 'uninstall'], ctx: click.Context,
         build: Callable[[click.Context, ServiceSettings], ServicePlan]) -> None:
    settings = _settings(ctx)
    plan = build(ctx, settings)
    match action:
        case 'generate':
            _generate(settings.kind, plan)
        case 'install':
            _install(settings.kind, plan, settings)
        case _:
            _uninstall(settings.kind, plan)


def _action(action: Literal['generate', 'install', 'uninstall'],
            build: Callable[[click.Context, ServiceSettings], ServicePlan]) -> Callable[..., None]:
    def callback(ctx: click.Context, _param: click.Parameter,
                 value: bool) -> None:  # ruff: ignore[boolean-type-hint-positional-argument]
        if not value or ctx.resilient_parsing:
            return
        setup_logging(debug=ctx.params.get('debug', False), loggers={'deltona': {}})
        try:
            _run(action, ctx, build)
        except sp.CalledProcessError as e:
            click.echo(f'`{" ".join(e.cmd)}` exited with status {e.returncode}.', err=True)
            raise click.Abort from e
        except FileNotFoundError as e:
            click.echo(f'{e.filename} is not installed.', err=True)
            raise click.Abort from e
        except PermissionError as e:
            click.echo(str(e), err=True)
            raise click.Abort from e
        ctx.exit()

    return callback


def service_flags(
    build: Callable[[click.Context, ServiceSettings], ServicePlan]
) -> Callable[[Callable[..., None]], Callable[..., None]]:
    """
    Add options that generate, install, or uninstall the service a command runs as, then exit.

    Apply the decorator directly below :py:func:`click.command`. Every other parameter of the
    command must already be attached.

    Parameters
    ----------
    build : Callable[[click.Context, ServiceSettings], ServicePlan]
        Builds the service from the parsed parameters of the command.

    Returns
    -------
    Callable[[Callable[..., None]], Callable[..., None]]
        The decorator.
    """
    def decorator(func: Callable[..., None]) -> Callable[..., None]:
        # Click processes eager parameters first and the rest in the order they were typed. Making
        # every other value eager lets an action see all values, wherever the action was typed.
        # Other actions expose no value and run after the values they read.
        for param in getattr(func, '__click_params__', ()):
            if param.expose_value:
                param.is_eager = True
        settings = (
            click.option('-k',
                         '--kind',
                         callback=_collect,
                         expose_value=False,
                         is_eager=True,
                         type=click.Choice(get_args(ServiceKind)),
                         help='Service manager to target. Defaults to the one native to the'
                         ' current platform.'),
            click.option('--name',
                         callback=_collect,
                         expose_value=False,
                         is_eager=True,
                         help='Service name. Defaults to a name based on the command.'),
            click.option('--no-enable',
                         callback=_collect,
                         expose_value=False,
                         is_eager=True,
                         is_flag=True,
                         help='Write the service definition without starting the service.'),
            click.option('--service-user',
                         callback=_collect,
                         expose_value=False,
                         is_eager=True,
                         help='Account a systemd-system service runs as.'),
        )
        actions = (
            click.option('--generate-service',
                         callback=_action('generate', build),
                         expose_value=False,
                         is_flag=True,
                         help='Print the service definition, then exit.'),
            click.option('--install-service',
                         callback=_action('install', build),
                         expose_value=False,
                         is_flag=True,
                         help='Install the service with its credentials, then exit. Secrets come'
                         ' from the keyring, or are prompted for.'),
            click.option('--uninstall-service',
                         callback=_action('uninstall', build),
                         expose_value=False,
                         is_flag=True,
                         help='Remove the service and its credentials, then exit.'),
        )
        for option in reversed((*settings, *actions)):
            func = option(func)
        return func

    return decorator
