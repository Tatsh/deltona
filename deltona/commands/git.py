"""Git commands."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from time import sleep
from typing import TYPE_CHECKING, Any
import getpass
import os
import re
import webbrowser

from bascom import setup_logging
import anyio
import click

from deltona.actions import find_retryable_runs, rerun_failed_jobs
from deltona.commands.service_flags import (
    ServicePlan,
    ServiceSettings,
    keyring_credential,
    keyring_secret,
    service_flags,
)
from deltona.constants import CONTEXT_SETTINGS
from deltona.git import (
    DEFAULT_SWEEP_SECONDS,
    DEPENDABOT_LOGIN,
    KEYRING_SERVICE,
    PRE_COMMIT_CI_LOGIN,
    BotMergeError,
    DependabotMergeError,
    PreCommitCICloseError,
    PreCommitCIMergeError,
    close_pre_commit_ci_pull_requests,
    convert_git_ssh_url_to_https,
    get_github_default_branch,
    github_token,
    merge_dependabot_pull_requests,
    merge_pre_commit_ci_pull_requests,
    watch_and_merge,
)
from deltona.gmail import (
    KEYRING_SERVICE as GMAIL_KEYRING_SERVICE,
    SCOPE as GMAIL_SCOPE,
    GmailAuthorizationError,
    GmailError,
    authorize,
)
from deltona.services import KEYRING_CREDENTIAL_NAME, service_executable
from deltona.string import pluralize, slugify

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from git import Repo

    from deltona.actions import RetryCandidate


def _get_git_repo() -> Repo:  # pragma: no cover
    from git import Repo  # ruff:ignore[import-outside-top-level]

    return Repo(search_parent_directories=True)


@click.command(context_settings=CONTEXT_SETTINGS)
@click.argument('origin_name', metavar='ORIGIN_NAME', default='origin')
@click.option('-b', '--base-url', help='Base URL for enterprise.')
@click.option('-d', '--debug', is_flag=True, help='Enable debug output.')
@click.option('-u', '--username', default=getpass.getuser(), help='Username (passed to keyring).')
def git_checkout_default_branch_main(username: str,
                                     base_url: str | None = None,
                                     origin_name: str = 'origin',
                                     *,
                                     debug: bool = False) -> None:
    """
    Checkout to the default branch.

    For repositories whose origin is on GitHub only.

    To set a token, ``keyring set tmu-github-api "${USER}"``. The token must have
    access to the public_repo or repo scope.
    """  # ruff:ignore[undocumented-raised-exception]
    import keyring  # ruff:ignore[import-outside-top-level]

    setup_logging(debug=debug, loggers={'deltona': {}, 'keyring': {}, 'urllib3': {}})
    token = keyring.get_password('tmu-github-api', username)
    if not token:
        click.echo('No token.', err=True)
        raise click.Abort
    repo = _get_git_repo()
    default_branch = anyio.run(
        partial(get_github_default_branch,
                base_url=base_url,
                origin_name=origin_name,
                repo=repo,
                token=token))
    next(b for b in repo.heads if b.name == default_branch).checkout()


@click.command(context_settings=CONTEXT_SETTINGS)
@click.argument('origin_name', metavar='ORIGIN_NAME', default='origin')
@click.option('-b', '--base-url', help='Base URL for enterprise.')
@click.option('-d', '--debug', is_flag=True, help='Enable debug output.')
@click.option('-u', '--username', default=getpass.getuser(), help='Username (passed to keyring).')
@click.option('-r',
              '--remote',
              is_flag=True,
              help='Rebase with the origin copy of the default branch.')
def git_rebase_default_branch_main(username: str,
                                   base_url: str | None = None,
                                   origin_name: str = 'origin',
                                   *,
                                   debug: bool = False,
                                   remote: bool = False) -> None:
    """
    Rebase the current head with the default branch.

    For repositories whose origin is on GitHub only.

    To set a token, ``keyring set tmu-github-api "${USER}"``. The token must have
    access to the public_repo or repo scope.
    """  # ruff:ignore[undocumented-raised-exception]
    import keyring  # ruff:ignore[import-outside-top-level]

    setup_logging(debug=debug, loggers={'deltona': {}, 'gidgethub': {}, 'keyring': {}})
    token = keyring.get_password('tmu-github-api', username)
    if not token:
        click.echo('No token.', err=True)
        raise click.Abort
    repo = _get_git_repo()
    default_branch = anyio.run(
        partial(get_github_default_branch,
                base_url=base_url,
                origin_name=origin_name,
                repo=repo,
                token=token))
    repo.git.rebase(f'{origin_name}/{default_branch}' if remote else default_branch)


@click.command(context_settings=CONTEXT_SETTINGS)
@click.argument('name', default='origin')
def git_open_main(name: str = 'origin') -> None:
    """Open assumed repository web representation (GitHub, GitLab, etc) based on the origin."""
    url = _get_git_repo().remote(name).url
    if re.search(r'^https?://', url):
        webbrowser.open(url)
        return
    webbrowser.open(convert_git_ssh_url_to_https(url))


def _run_bot_merge_with_retry(make_runner: Callable[[tuple[str, ...] | None],
                                                    Callable[[], Awaitable[None]]],
                              initial_repos: tuple[str, ...] | None,
                              error_class: type[BotMergeError], delay: float) -> None:
    repos = initial_repos
    while True:
        try:
            anyio.run(make_runner(repos))
            break
        except error_class as e:
            click.echo(f'Repositories with remaining {e.bot_label} pull requests:')
            for full_name in sorted(e.remaining):
                count = e.remaining[full_name]
                click.echo(f'  {full_name}: {count} {pluralize(count, "pull request")}')
            click.echo(f'Sleeping for {delay} seconds.')
            sleep(delay)
            repos = tuple(sorted(e.remaining))


def _gmail_reauthorize_help(command: str, email: str) -> str:
    return ('Authorise again with:\n\n'
            f'  {command} --authorize-gmail --email {email}\n\n'
            'The OAuth client already stored for that address is reused, so there is nothing to '
            'create or download. Consent expires after seven days while the publishing status of '
            'the application is Testing; publishing it in the Google Cloud console stops that.')


def _gmail_setup_help(command: str, email: str) -> str:
    return (f'Gmail archiving has never been set up for {email}. Once only:\n\n'
            '  1. In the Google Cloud console, enable the Gmail API for a project.\n'
            f'  2. Configure the OAuth consent screen and add the scope {GMAIL_SCOPE}.\n'
            '     Publish the application, otherwise consent expires after seven days.\n'
            '  3. Create an OAuth client ID of type "Desktop app" and download its JSON.\n\n'
            'Then authorise with:\n\n'
            f'  {command} --authorize-gmail --client-secret PATH --email {email}\n\n'
            'Later authorisations need only --authorize-gmail --email, since the client is '
            'stored.')


def _authorize_gmail(ctx: click.Context, _param: click.Parameter,
                     value: bool) -> None:  # ruff: ignore[boolean-annotated-positional-parameter]
    import keyring  # ruff:ignore[import-outside-top-level]

    if not value or ctx.resilient_parsing:
        return
    setup_logging(debug=ctx.params.get('debug', False), loggers={'deltona': {}, 'keyring': {}})
    client_secret: Path | None = ctx.params.get('client_secret')
    if not (email := ctx.params.get('email')):
        msg = '--authorize-gmail requires --email.'
        raise click.UsageError(msg, ctx=ctx)
    # Re-authorising reuses the client already stored beside the refresh token. Only the very
    # first authorisation needs the JSON from the Google Cloud console.
    client = (client_secret.read_text() if client_secret else keyring.get_password(
        GMAIL_KEYRING_SERVICE, email))
    if not client:
        msg = (f'No OAuth client is stored for {email}, so --client-secret is required.\n\n'
               f'{_gmail_setup_help(ctx.command_path, email)}')
        raise click.ClickException(msg)
    try:
        credentials = authorize(client,
                                notify=click.echo,
                                read_redirect=partial(click.prompt, '\nPasted URL'))
    except GmailError as e:
        raise click.ClickException(str(e)) from e
    keyring.set_password(GMAIL_KEYRING_SERVICE, email, credentials)
    click.echo(f'Stored Google credentials for {email}.')
    ctx.exit()


def _service_name(program: str, username: str) -> str:
    # The username is part of the name so that one machine can run a service per GitHub account.
    return f'{program}-{slugify(username)}'


def _daemon_command(program: str, username: str, *, forwarded: Mapping[str, Any],
                    sweep: float) -> list[str]:
    # The console script name rather than whatever argv[0] happened to be, so that the definition
    # does not depend on how the command that wrote it was invoked.
    command = [service_executable(program), '--watch', '-u', username, '--sweep', str(sweep)]
    # A match statement reads better here, but yapf and Ruff disagree about the spacing of the
    # `False | None` pattern, so one of them rejects whatever the other writes.
    for flag, value in sorted(forwarded.items()):
        if value is True:
            command.append(flag)
        elif isinstance(value, tuple):
            for item in value:
                command += [flag, str(item)]
        elif value is not None and value is not False:
            command += [flag, str(value)]
    return command


def _merge_bot_service(
        program: str,
        verb: str = 'Merge') -> Callable[[click.Context, ServiceSettings], ServicePlan]:
    def build(ctx: click.Context, settings: ServiceSettings) -> ServicePlan:
        params = ctx.params
        username: str = params['username']
        email: str | None = params.get('email')
        if params['archive_email'] and not email:
            # The credential can only include Gmail credentials for an address given here.
            msg = 'A service that archives email requires --email.'
            raise click.UsageError(msg)
        secrets: dict[str, Mapping[str, Callable[[], str]]] = {
            KEYRING_SERVICE: {
                username:
                    partial(keyring_secret, KEYRING_SERVICE, username,
                            f'GitHub token for {username}')
            }
        }
        if email:
            secrets[GMAIL_KEYRING_SERVICE] = {
                email:
                    partial(keyring_secret, GMAIL_KEYRING_SERVICE, email,
                            f'Google credentials JSON for {email}, as --authorize-gmail stored it')
            }
        return ServicePlan(command=_daemon_command(program,
                                                   username,
                                                   forwarded={
                                                       '-A': params['archive_email'],
                                                       '-b': params['base_url'],
                                                       '-E': email,
                                                       '-M': params['max_concurrent_http_requests'],
                                                       '-N': params['mark_notifications_done'],
                                                       '-r': params['repos'] or None,
                                                       '--concurrency': params['concurrency'],
                                                       '--delay': params['delay']
                                                   },
                                                   sweep=params['sweep']),
                           name=settings.name or _service_name(program, username),
                           options={
                               'description': f'{verb} bot pull requests on GitHub for {username}.',
                               'harden': True,
                               'user': settings.service_user
                           },
                           secrets={KEYRING_CREDENTIAL_NAME: partial(keyring_credential, secrets)})

    return build


def _run_merge_command(merge: Callable[..., Awaitable[None]], error_class: type[BotMergeError], *,
                       archive_email: bool, base_url: str | None, bot_login: str, concurrency: int,
                       delay: float, email: str | None, mark_notifications_done: bool,
                       max_concurrent_http_requests: int, repos: tuple[str, ...], sweep: float,
                       username: str, watch: bool) -> None:
    if not (token := github_token(username)):
        click.echo('No token.', err=True)
        raise click.Abort

    def make_runner(current_repos: tuple[str, ...] | None) -> Callable[[], Awaitable[None]]:
        return partial(merge,
                       archive_email=archive_email,
                       base_url=base_url,
                       concurrency=concurrency,
                       email=email,
                       mark_notifications_done=mark_notifications_done,
                       max_concurrent_http_requests=max_concurrent_http_requests,
                       repos=current_repos,
                       token=token)

    if watch:
        anyio.run(
            partial(watch_and_merge,
                    make_runner(repos or None),
                    base_url=base_url,
                    bot_login=bot_login,
                    sweep=sweep,
                    token=token))
        return
    _run_bot_merge_or_abort(make_runner, repos or None, error_class, delay, email)


def _run_bot_merge_or_abort(make_runner: Callable[[tuple[str, ...] | None],
                                                  Callable[[], Awaitable[None]]],
                            initial_repos: tuple[str, ...] | None, error_class: type[BotMergeError],
                            delay: float, email: str | None) -> None:
    try:
        _run_bot_merge_with_retry(make_runner, initial_repos, error_class, delay)
    except GmailError as e:
        command = click.get_current_context().command_path
        address = email or 'ADDRESS'
        # An OAuth client is already stored whenever the authorisation itself was refused, so
        # nothing has to be created again.
        help_text = (_gmail_reauthorize_help(command, address) if isinstance(
            e, GmailAuthorizationError) else _gmail_setup_help(command, address))
        click.echo(f'{e}\n\n{help_text}', err=True)
        raise click.Abort from e


def _merge_options(func: Callable[..., None]) -> Callable[..., None]:
    for option in reversed((
            click.option('-A',
                         '--archive-email',
                         is_flag=True,
                         help='Archive the Gmail thread for each merged or closed pull request.'),
            click.option('--authorize-gmail',
                         callback=_authorize_gmail,
                         expose_value=False,
                         is_flag=True,
                         help='Only authorise Gmail access and store the credentials, then exit.'),
            click.option('-b', '--base-url', help='Base URL for enterprise.'),
            click.option(
                '--client-secret',
                is_eager=True,
                type=click.Path(dir_okay=False, exists=True, path_type=Path),
                help='Client secret JSON from the Google Cloud console, for --authorize-gmail.'),
            click.option('-d', '--debug', is_eager=True, is_flag=True, help='Enable debug output.'),
            click.option('--delay',
                         type=float,
                         default=120,
                         help='Delay in seconds between attempts.'),
            click.option(
                '-E',
                '--email',
                is_eager=True,
                help='Email address to archive mail for. Defaults to the GitHub account address.'),
            click.option('--concurrency',
                         type=int,
                         default=os.cpu_count() or 1,
                         help='Maximum number of repositories processed in parallel.'),
            click.option('-M',
                         '--max-concurrent-http-requests',
                         type=int,
                         default=3,
                         help='Hard cap on simultaneous in-flight HTTP requests.'),
            click.option('-N',
                         '--mark-notifications-done',
                         is_flag=True,
                         help='Mark the GitHub notification for each merged or closed pull request '
                         'as done.'),
            click.option('-r',
                         '--repo',
                         'repos',
                         multiple=True,
                         help='Specific repository to process as NAME or OWNER/NAME. '
                         'May be passed multiple times.'),
            click.option('--sweep',
                         default=DEFAULT_SWEEP_SECONDS,
                         show_default=True,
                         type=float,
                         help='Longest wait in seconds between passes over every repository.'),
            click.option('-u', '--username', default=getpass.getuser(), help='Username.'),
            click.option('-w',
                         '--watch',
                         is_flag=True,
                         help='Run continuously, acting whenever the bot opens a pull request.'),
    )):
        func = option(func)
    return func


@click.command(context_settings=CONTEXT_SETTINGS)
@service_flags(_merge_bot_service('merge-dependabot-prs'))
@_merge_options
def merge_dependabot_prs_main(
        username: str,
        repos: tuple[str, ...] = (),
        base_url: str | None = None,
        delay: float = 120,
        concurrency: int = 1,
        max_concurrent_http_requests: int = 3,
        email: str | None = None,
        # Consumed by the --authorize-gmail callback.
        client_secret: Path | None = None,  # ruff:ignore[unused-function-parameter]
        sweep: float = DEFAULT_SWEEP_SECONDS,
        *,
        archive_email: bool = False,
        debug: bool = False,
        mark_notifications_done: bool = False,
        watch: bool = False) -> None:
    """
    Merge pull requests made by Dependabot on GitHub.

    --watch keeps running and merges whenever GitHub notifies about a pull request, and sweeps
    every repository every --sweep seconds regardless. A notification arrives only for a repository
    the account is subscribed to and has new pull request notifications enabled for, so the sweep
    is what makes the daemon correct rather than merely quick.

    A systemd service reads the GitHub token, and the Gmail credentials for --email, from an
    encrypted credential that --install-service fills from the keyring. The service needs
    systemd-creds-keyring installed beside deltona.
    """
    setup_logging(debug=debug,
                  loggers={
                      'deltona': {},
                      'keyring': {},
                      'urllib3': {},
                      'urllib3.util.retry': {
                          'level': 'WARNING'
                      }
                  })
    _run_merge_command(merge_dependabot_pull_requests,
                       DependabotMergeError,
                       archive_email=archive_email,
                       base_url=base_url,
                       bot_login=DEPENDABOT_LOGIN,
                       concurrency=concurrency,
                       delay=delay,
                       email=email,
                       mark_notifications_done=mark_notifications_done,
                       max_concurrent_http_requests=max_concurrent_http_requests,
                       repos=repos,
                       sweep=sweep,
                       username=username,
                       watch=watch)


@click.command(context_settings=CONTEXT_SETTINGS)
@service_flags(_merge_bot_service('merge-pre-commit-prs'))
@_merge_options
def merge_pre_commit_ci_prs_main(
        username: str,
        repos: tuple[str, ...] = (),
        base_url: str | None = None,
        delay: float = 120,
        concurrency: int = 1,
        max_concurrent_http_requests: int = 3,
        email: str | None = None,
        # Consumed by the --authorize-gmail callback.
        client_secret: Path | None = None,  # ruff:ignore[unused-function-parameter]
        sweep: float = DEFAULT_SWEEP_SECONDS,
        *,
        archive_email: bool = False,
        debug: bool = False,
        mark_notifications_done: bool = False,
        watch: bool = False) -> None:
    """
    Merge pull requests made by pre-commit.ci on GitHub.

    --watch keeps running and merges whenever GitHub notifies about a pull request, and sweeps
    every repository every --sweep seconds regardless. A notification arrives only for a repository
    the account is subscribed to and has new pull request notifications enabled for, so the sweep
    is what makes the daemon correct rather than merely quick.

    A systemd service reads the GitHub token, and the Gmail credentials for --email, from an
    encrypted credential that --install-service fills from the keyring. The service needs
    systemd-creds-keyring installed beside deltona.
    """
    setup_logging(debug=debug, loggers={'deltona': {}, 'keyring': {}, 'urllib3': {}})
    _run_merge_command(merge_pre_commit_ci_pull_requests,
                       PreCommitCIMergeError,
                       archive_email=archive_email,
                       base_url=base_url,
                       bot_login=PRE_COMMIT_CI_LOGIN,
                       concurrency=concurrency,
                       delay=delay,
                       email=email,
                       mark_notifications_done=mark_notifications_done,
                       max_concurrent_http_requests=max_concurrent_http_requests,
                       repos=repos,
                       sweep=sweep,
                       username=username,
                       watch=watch)


@click.command(context_settings=CONTEXT_SETTINGS)
@service_flags(_merge_bot_service('close-pre-commit-prs', 'Close'))
@_merge_options
def close_pre_commit_ci_prs_main(
        username: str,
        repos: tuple[str, ...] = (),
        base_url: str | None = None,
        delay: float = 120,
        concurrency: int = 1,
        max_concurrent_http_requests: int = 3,
        email: str | None = None,
        # Consumed by the --authorize-gmail callback.
        client_secret: Path | None = None,  # ruff:ignore[unused-function-parameter]
        sweep: float = DEFAULT_SWEEP_SECONDS,
        *,
        archive_email: bool = False,
        debug: bool = False,
        mark_notifications_done: bool = False,
        watch: bool = False) -> None:
    """
    Close pull requests made by pre-commit.ci on GitHub.

    pre-commit.ci cannot turn its autoupdate off. This closes its autoupdate pull requests in
    repositories where Dependabot updates the hooks instead.

    --watch keeps running and closes whenever GitHub notifies about a pull request, and sweeps
    every repository every --sweep seconds regardless. A notification arrives only for a repository
    the account is subscribed to and has new pull request notifications enabled for, so the sweep
    is what makes the daemon correct rather than merely quick.

    A systemd service reads the GitHub token, and the Gmail credentials for --email, from an
    encrypted credential that --install-service fills from the keyring. The service needs
    systemd-creds-keyring installed beside deltona.
    """
    setup_logging(debug=debug, loggers={'deltona': {}, 'keyring': {}, 'urllib3': {}})
    _run_merge_command(close_pre_commit_ci_pull_requests,
                       PreCommitCICloseError,
                       archive_email=archive_email,
                       base_url=base_url,
                       bot_login=PRE_COMMIT_CI_LOGIN,
                       concurrency=concurrency,
                       delay=delay,
                       email=email,
                       mark_notifications_done=mark_notifications_done,
                       max_concurrent_http_requests=max_concurrent_http_requests,
                       repos=repos,
                       sweep=sweep,
                       username=username,
                       watch=watch)


def _describe(candidate: RetryCandidate) -> str:
    return (f'{candidate.repo} run {candidate.run_id} ({candidate.workflow or "unnamed"}): '
            f'job {candidate.job or "unnamed"}, step {candidate.step!r}. {candidate.rule.reason}')


@click.command(context_settings=CONTEXT_SETTINGS)
@click.option('-b', '--base-url', help='Base URL for enterprise.')
@click.option('--concurrency',
              type=int,
              default=4,
              help='Maximum number of repositories examined in parallel.')
@click.option('-d', '--debug', is_flag=True, help='Enable debug output.')
@click.option('-n',
              '--dry-run',
              is_flag=True,
              help='Only report what would be started again, without starting anything.')
@click.option('-m',
              '--max-attempts',
              type=int,
              default=2,
              help='Leave a run alone once it has been attempted this many times.')
@click.option('-r',
              '--repo',
              'repos',
              multiple=True,
              help='Specific repository to examine as NAME or OWNER/NAME. '
              'May be passed multiple times.')
@click.option('-s',
              '--since',
              default=None,
              help='Only consider runs created on or after this date, as YYYY-MM-DD. '
              'Defaults to a day ago.')
@click.option('-u', '--username', default=getpass.getuser(), help='Username.')
@click.option('-y',
              '--yes',
              expose_value=False,
              is_flag=True,
              help='Accepted and ignored. Starting the runs again is already the default.')
def retry_gh_jobs_main(username: str,
                       repos: tuple[str, ...] = (),
                       base_url: str | None = None,
                       concurrency: int = 4,
                       max_attempts: int = 2,
                       since: str | None = None,
                       *,
                       debug: bool = False,
                       dry_run: bool = False) -> None:
    """
    Run failed GitHub Actions jobs again where the failure was not the code's fault.

    Only failures matching a known transient signature are considered, such as a Coveralls server
    error or a package source refusing a request. A test failure, a type error, or anything under
    Dependabot is left alone.

    Matching runs are started again unless --dry-run is passed.
    """  # ruff:ignore[undocumented-raised-exception]
    import keyring  # ruff:ignore[import-outside-top-level]

    setup_logging(debug=debug, loggers={'deltona': {}, 'keyring': {}, 'urllib3': {}})
    if not (token := keyring.get_password('tmu-github-api', username)):
        click.echo('No token.', err=True)
        raise click.Abort
    if since is None:
        since = (datetime.now(tz=UTC) - timedelta(days=1)).strftime('%Y-%m-%d')
    candidates = anyio.run(
        partial(find_retryable_runs,
                base_url=base_url,
                concurrency=concurrency,
                max_attempts=max_attempts,
                repos=repos or None,
                since=since,
                token=token))
    if not candidates:
        click.echo('No failed runs worth starting again.')
        return
    for candidate in candidates:
        click.echo(_describe(candidate))
    count = len(candidates)
    if dry_run:
        click.echo(f'\n{count} {pluralize(count, "run")} would be started again. '
                   'Drop --dry-run to do it.')
        return
    started = anyio.run(
        partial(rerun_failed_jobs, base_url=base_url, candidates=candidates, token=token))
    click.echo(f'\nStarted {started} of {count} {pluralize(count, "run")} again.')
    if started != count:
        raise click.exceptions.Exit(1)
