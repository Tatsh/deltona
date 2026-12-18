local utils = import 'utils.libsonnet';

{
  uses_user_defaults: true,
  // Project-specific
  local settings = self,
  description: 'A lot of uncategorised utilities.',
  keywords: ['bluetooth', 'command line', 'file management', 'git', 'multimedia'],
  project_name: 'deltona',
  version: '0.7.0',
  want_claude: true,
  want_main: false,  // Multiple entry points.
  want_flatpak: true,
  publishing+: { flathub: 'sh.tat.deltona' },
  security_policy_supported_versions: { '0.7.x': ':white_check_mark:' },
  want_man: true,
  want_snap: true,
  has_multiple_entry_points: true,
  pyproject+: {
    project+: {
      classifiers: utils.pyprojectClassifiers(settings, [
        'Environment :: Console',
        'Intended Audience :: End Users/Desktop',
        'Intended Audience :: Information Technology',
        'Intended Audience :: System Administrators',
        'Operating System :: POSIX :: Linux',
        'Operating System :: MacOS',
        'Operating System :: Microsoft :: Windows',
        'Topic :: Desktop Environment',
        'Topic :: Desktop Environment :: K Desktop Environment (KDE)',
        'Topic :: File Formats',
        'Topic :: Games/Entertainment',
        'Topic :: Internet :: WWW/HTTP :: Browsers',
        'Topic :: Multimedia',
        'Topic :: System :: Hardware',
        'Topic :: System :: Systems Administration',
        'Topic :: Utilities',
      ]),
      scripts: {
        deltona: 'deltona.commands.main:main',
        // admin
        'clean-old-kernels-modules': 'deltona.commands.admin:clean_old_kernels_and_modules_main',
        htmltree: 'deltona.commands.admin:generate_html_dir_tree_main',
        'kconfig-to-commands': 'deltona.commands.admin:kconfig_to_commands_main',
        'kconfig-to-json': 'deltona.commands.admin:kconfig_to_json_main',
        'list-luks-dead-disks': 'deltona.commands.admin:list_luks_dead_disks_main',
        'patch-bundle': 'deltona.commands.admin:patch_bundle_main',
        'rclone-bisyncd': 'deltona.commands.admin:rclone_bisyncd_main',
        'rclone-download': 'deltona.commands.admin:rclone_download_main',
        'rclone-drive-changes': 'deltona.commands.admin:rclone_drive_changes_main',
        'show-disks': 'deltona.commands.admin:show_disks_main',
        'slug-rename': 'deltona.commands.admin:slug_rename_main',
        smv: 'deltona.commands.admin:smv_main',
        'systemd-reset-tpm-cryptenroll': 'deltona.commands.admin:reset_tpm_enrollments_main',
        // desktop
        'connect-g603': 'deltona.commands.desktop:connect_g603_main',
        'fix-mime-assocs': 'deltona.commands.desktop:fix_mime_associations_main',
        'inhibit-notifications': 'deltona.commands.desktop:inhibit_notifications_main',
        'kill-gamescope': 'deltona.commands.desktop:kill_gamescope_main',
        'mpv-sbs': 'deltona.commands.desktop:mpv_sbs_main',
        umpv: 'deltona.commands.desktop:umpv_main',
        'upload-to-imgbb': 'deltona.commands.desktop:upload_to_imgbb_main',
        'flac-dir-finalize': 'deltona.commands.media:flac_dir_finalize_main',
        // git
        'close-pre-commit-prs': 'deltona.commands.git:close_pre_commit_ci_prs_main',
        'git-checkout-default-branch': 'deltona.commands.git:git_checkout_default_branch_main',
        'git-co-default-branch': 'deltona.commands.git:git_checkout_default_branch_main',
        'git-open': 'deltona.commands.git:git_open_main',
        'git-rebase-default-branch': 'deltona.commands.git:git_rebase_default_branch_main',
        'merge-dependabot-prs': 'deltona.commands.git:merge_dependabot_prs_main',
        'merge-pre-commit-prs': 'deltona.commands.git:merge_pre_commit_ci_prs_main',
        'retry-gh-jobs': 'deltona.commands.git:retry_gh_jobs_main',
        // media
        'add-cdda-times': 'deltona.commands.media:add_cdda_times_main',
        'add-info-json': 'deltona.commands.media:add_info_json_main',
        audio2vid: 'deltona.commands.media:audio2vid_main',
        'cddb-query': 'deltona.commands.media:cddb_query_main',
        'display-info-json': 'deltona.commands.media:display_info_json_main',
        'encode-dashcam': 'deltona.commands.media:encode_dashcam_main',
        hlg2sdr: 'deltona.commands.media:hlg2sdr_main',
        'ke-ebook-ex': 'deltona.commands.media:ke_ebook_ex_main',
        mp4json: 'deltona.commands.media:add_info_json_main',
        'mp4json-display': 'deltona.commands.media:display_info_json_main',
        'mvid-rename': 'deltona.commands.media:mvid_rename_main',
        'show-info-json': 'deltona.commands.media:display_info_json_main',
        'supported-audio-input-formats': 'deltona.commands.media:supported_audio_input_formats_main',
        tbc2srt: 'deltona.commands.media:tbc2srt_main',
        uiso: 'deltona.commands.media:ultraiso_main',
        'wait-for-disc': 'deltona.commands.media:wait_for_disc_main',
        // misc
        adp: 'deltona.commands.misc:adp_main',
        burnrariso: 'deltona.commands.misc:burnrariso_main',
        gogextract: 'deltona.commands.misc:gogextract_main',
        'remove-trailing-commas': 'deltona.commands.misc:remove_trailing_commas_main',
        'unpack-0day': 'deltona.commands.misc:unpack_0day_main',
        // string
        cssq: 'deltona.commands.string:cssq_main',
        fullwidth2ascii: 'deltona.commands.string:fullwidth2ascii_main',
        'is-ascii': 'deltona.commands.string:is_ascii_main',
        'is-bin': 'deltona.commands.string:is_bin_main',
        json2yaml: 'deltona.commands.string:json2yaml_main',
        netloc: 'deltona.commands.string:urldecode_main',
        pl2json: 'deltona.commands.string:pl2json_main',
        sanitize: 'deltona.commands.string:sanitize_main',
        slugify: 'deltona.commands.string:slugify_main',
        'title-fixer': 'deltona.commands.string:title_fixer_main',
        trim: 'deltona.commands.string:trim_main',
        ucwords: 'deltona.commands.string:ucwords_main',
        underscorize: 'deltona.commands.string:underscorize_main',
        urldecode: 'deltona.commands.string:urldecode_main',
        // wine
        'kill-wine': 'deltona.commands.wine:kill_wine_main',
        'patch-uiso-font': 'deltona.commands.wine:patch_ultraiso_font_main',
        'set-wine-fonts': 'deltona.commands.wine:set_wine_fonts_main',
        unix2wine: 'deltona.commands.wine:unix2wine_main',
        'unregister-wine-assocs': 'deltona.commands.wine:unregister_wine_file_associations_main',
        winegoginstall: 'deltona.commands.wine:winegoginstall_main',
        wineshell: 'deltona.commands.wine:wineshell_main',
        // www
        'check-bookmarks-html': 'deltona.commands.www:check_bookmarks_html_main',
        'chrome-bisect-flags': 'deltona.commands.www:chrome_bisect_flags_main',
        'chrome-dump': 'deltona.commands.chrome:chrome_dump',
        'fix-pwa-icon': 'deltona.commands.www:fix_chromium_pwa_icon_main',
        'where-from': 'deltona.commands.www:where_from_main',
      },
    },
    tool+: {
      poetry+: {
        dependencies+: {
          anyio: utils.latestPypiPackageVersionCaret('anyio'),
          'async-lru': utils.latestPypiPackageVersionCaret('async-lru'),
          bascom: utils.latestPypiPackageVersionCaret('bascom'),
          beautifulsoup4: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('beautifulsoup4'),
          },
          binaryornot: utils.latestPypiPackageVersionCaret('binaryornot'),
          click: utils.latestPypiPackageVersionCaret('click'),
          cryptography: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('cryptography'),
          },
          gidgethub: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('gidgethub'),
          },
          gitpython: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('gitpython'),
          },
          html5lib: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('html5lib'),
          },
          keyring: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('keyring'),
          },
          mutagen: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('mutagen'),
          },
          paramiko: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('paramiko'),
          },
          pathspec: utils.latestPypiPackageVersionCaret('pathspec'),
          pexpect: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('pexpect'),
          },
          pillow: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('pillow'),
          },
          platformdirs: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('platformdirs'),
          },
          psutil: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('psutil'),
          },
          pydbus: {
            optional: true,
            platform: 'linux',
            version: utils.latestPypiPackageVersionCaret('pydbus'),
          },
          pygobject: {
            optional: true,
            platform: 'linux',
            version: utils.latestPypiPackageVersionCaret('pygobject'),
          },
          pyperclip: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('pyperclip'),
          },
          'python-xz': {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('python-xz'),
          },
          pyyaml: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('pyyaml'),
          },
          niquests: utils.latestPypiPackageVersionCaret('niquests'),
          rich: utils.latestPypiPackageVersionCaret('rich'),
          send2trash: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('send2trash'),
          },
          soupsieve: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('soupsieve'),
          },
          tomlkit: utils.latestPypiPackageVersionCaret('tomlkit'),
          unidecode: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('unidecode'),
          },
          watchdog: {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('watchdog'),
          },
          'yt-dlp': {
            optional: true,
            version: utils.latestPypiPackageVersionCaret('yt-dlp'),
          },
        },
        extras: {
          admin: ['keyring', 'paramiko', 'platformdirs', 'watchdog'],
          chrome: ['cryptography', 'keyring', 'platformdirs'],
          desktop: ['pydbus', 'pygobject', 'pyperclip'],
          git: ['gidgethub', 'gitpython', 'keyring', 'platformdirs'],
          media: ['keyring', 'mutagen', 'platformdirs', 'send2trash'],
          string: ['unidecode', 'pyyaml', 'yt-dlp'],
          wine: ['pexpect', 'platformdirs', 'psutil', 'python-xz'],
          www: ['beautifulsoup4', 'html5lib', 'keyring', 'pillow'],
        },
        group+: {
          dev+: {
            dependencies+: {
              'pydbus-stubs': { platform: 'linux', version: '^0' },
              'types-beautifulsoup4': utils.latestPypiPackageVersionCaret('types-beautifulsoup4'),
              'types-binaryornot': utils.latestPypiPackageVersionCaret('types-binaryornot'),
              'types-paramiko': utils.latestPypiPackageVersionCaret('types-paramiko'),
              'types-pexpect': utils.latestPypiPackageVersionCaret('types-pexpect'),
              'types-pillow': utils.latestPypiPackageVersionCaret('types-pillow'),
              'types-psutil': utils.latestPypiPackageVersionCaret('types-psutil'),
              'types-pyperclip': utils.latestPypiPackageVersionCaret('types-pyperclip'),
              'types-pyyaml': utils.latestPypiPackageVersionCaret('types-pyyaml'),
              'types-send2trash': utils.latestPypiPackageVersionCaret('types-send2trash'),
              'types-yt-dlp': utils.latestPypiPackageVersionCaret('types-yt-dlp'),
            },
          },
          docs+: {
            dependencies+: {
              'sphinx-click': utils.latestPypiPackageVersionCaret('sphinx-click'),
            },
          },
          tests+: {
            dependencies+: {
              'pytest-asyncio': utils.latestPypiPackageVersionCaret('pytest-asyncio'),
            },
          },
        },
      },
      commitizen+: {
        // The generated man page carries the version in its .TH line and in the NAME section, so
        // cz must rewrite it too.
        version_files+: ['docs/badges.rst', 'man/' + settings.project_name + '.1'],
      },
      pytest+: {
        ini_options+: {
          filterwarnings+: [
            'ignore::async_lru.AlruCacheLoopResetWarning',
            'ignore:GLib.unix_signal_add_full is deprecated:',
          ],
        },
      },
      ruff+: {
        lint+: {
          // Executables such as ffmpeg and killall are deliberately resolved through PATH.
          ignore+: ['S607'],
          pylint+: {
            'max-nested-blocks': 6,
            'max-statements': 150,
          },
        },
      },
      uv+: {
        'exclude-newer-package': {
          'pydbus-stubs': false,
        },
      },
    },
  },
  pyinstaller+: {
    include_only: ['deltona'],
    collect_data: ['binaryornot'],
    collect_submodules: ['deltona'],
    test_commands: ['add-cdda-times --help'],
    uv_sync_args: ['--all-extras', '--all-groups'],
    vcpkg: {
      enabled: true,
      targets: {
        'windows-11-arm': {
          triplet: 'arm64-windows',
          packages: ['openssl'],
        },
      },
    },
  },
  appimage+: {
    include_only: ['deltona'],
    test_commands: ['add-cdda-times --help'],
    uv_sync_args: ['--all-extras', '--all-groups'],
    // Every package named by an entry in pyproject.optional-dependencies, so that the AppImage
    // carries all of them. Omitting one breaks `deltona --help`, which imports every command
    // module.
    requirements_filter: 'beautifulsoup4|gidgethub|gitpython|html5lib|keyring|mutagen|paramiko|pexpect|pillow|platformdirs|psutil|pydbus|pygobject|pyperclip|python-xz|pyyaml|rich|send2trash|unidecode|watchdog|yt-dlp',
  },
  local apt_packages = ['libcairo2-dev', 'libgirepository-2.0-dev'],
  github+: {
    workflows+: {
      appimage+: {
        apt_packages: apt_packages,
      },
      pyinstaller+: {
        apt_packages: apt_packages,
      },
      qa+: {
        apt_packages: apt_packages,
      },
      tests+: {
        apt_packages: apt_packages,
      },
    },
  },
  snap_python_build_packages: [
    'libcairo2-dev',
    'libgirepository-2.0-dev',
    'pkg-config',
  ],
  // Override the snapcraft and flatpak sources so packagers build from the released git tag
  // instead of the local source directory. The version string is bumped on each release by cz.
  snapcraft+: {
    parts+: {
      [settings.project_name]+: {
        source: 'https://github.com/Tatsh/' + settings.project_name + '.git',
        'source-tag': 'v' + settings.version,
        'source-type': 'git',
      },
    },
  },
  flatpak+: {
    modules: [
      super.modules[0] + {
        sources: [
          {
            tag: 'v' + settings.version,
            type: 'git',
            url: 'https://github.com/Tatsh/' + settings.project_name + '.git',
          },
        ],
      },
    ],
  },
  docs_conf+: {
    config+: {
      autodoc_preserve_defaults: true,
    },
  },
  readthedocs+: {
    build+: {
      apt_packages: apt_packages,
      os: 'ubuntu-24.04',
    },
    sphinx+: {
      fail_on_warning: false,
    },
  },
}
