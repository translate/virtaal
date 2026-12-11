#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import os
import platform as platform_module
import sys

import pytest

from virtaal.common.platform import Platform


def test_windows():
    p = Platform(os_name='nt', sys_platform='win32')
    assert p.is_windows
    assert not p.is_mac
    assert not p.is_linux


def test_mac():
    p = Platform(os_name='posix', sys_platform='darwin')
    assert not p.is_windows
    assert p.is_mac
    assert not p.is_linux


def test_linux():
    p = Platform(os_name='posix', sys_platform='linux')
    assert not p.is_windows
    assert not p.is_mac
    assert p.is_linux


def test_frozen_is_independent_of_os():
    """is_frozen deliberately doesn't fold in is_windows - a frozen
    build exists on any platform and call sites combine the two flags
    themselves where that matters."""
    p = Platform(os_name='posix', sys_platform='darwin', frozen=True)
    assert p.is_mac
    assert p.is_frozen

    p = Platform(os_name='posix', sys_platform='darwin', frozen=False)
    assert not p.is_frozen


def test_defaults_fall_back_to_real_os_and_sys():
    p = Platform()
    assert p.is_windows == (os.name == 'nt')
    assert p.is_mac == (sys.platform == 'darwin')
    assert p.is_frozen == bool(getattr(sys, 'frozen', False))
    assert p.is_intel == (platform_module.machine() == 'x86_64')
    assert p.is_arm == (platform_module.machine() == 'arm64')
    assert p.is_flatpak == ('FLATPAK_ID' in os.environ)


def test_bundle_dir_is_the_executables_directory_when_frozen():
    p = Platform(frozen=True, executable='/fake/bundle/virtaal.exe')
    assert p.bundle_dir == '/fake/bundle'


def test_bundle_dir_is_none_when_not_frozen():
    p = Platform(frozen=False, executable='/fake/bundle/virtaal.exe')
    assert p.bundle_dir is None


def test_locale_dir_uses_the_bundle_dir_when_frozen():
    # Real bug this guards against: sys.prefix in a frozen build is the
    # build machine's own Python install prefix, not the bundle - the
    # app's own translations never loaded, in any language, because
    # gettext.translation() (fallback=True) silently found nothing at
    # that wrong path.
    p = Platform(frozen=True, executable='/fake/bundle/virtaal.exe', prefix='/wrong/build/prefix')
    assert p.locale_dir == os.path.join('/fake/bundle', 'share', 'locale')


def test_locale_dir_uses_sys_prefix_when_not_frozen():
    p = Platform(frozen=False, prefix='/fake/venv')
    assert p.locale_dir == os.path.join('/fake/venv', 'share', 'locale')


def test_locale_dir_is_under_app_in_flatpak():
    p = Platform(frozen=False, environ={'FLATPAK_ID': 'io.github.translate.Virtaal'})
    assert p.locale_dir == os.path.join('/app', 'share', 'locale')


def test_intel():
    p = Platform(machine='x86_64')
    assert p.is_intel
    assert not p.is_arm


def test_arm():
    p = Platform(machine='arm64')
    assert not p.is_intel
    assert p.is_arm


def test_flatpak():
    p = Platform(environ={'FLATPAK_ID': 'org.translate.Virtaal'})
    assert p.is_flatpak


def test_not_flatpak():
    p = Platform(environ={})
    assert not p.is_flatpak


def test_appimage():
    p = Platform(
        os_name='posix',
        sys_platform='linux',
        frozen=True,
        environ={'APPIMAGE': '/home/u/Virtaal-linux-x86_64.AppImage'},
    )
    assert p.is_appimage


def test_not_appimage_when_not_frozen():
    # Inherited by anything the AppImage starts.
    p = Platform(
        os_name='posix',
        sys_platform='linux',
        frozen=False,
        environ={'APPIMAGE': '/home/u/Virtaal-linux-x86_64.AppImage'},
    )
    assert not p.is_appimage


def test_bundles_spelling():
    p = Platform(
        os_name='posix',
        sys_platform='darwin',
        frozen=True,
        environ={'_VIRTAAL_BUNDLED_SPELLING': '1'},
    )
    assert p.bundles_spelling


def test_not_bundles_spelling():
    assert not Platform(frozen=True, environ={}).bundles_spelling
    # Inherited by anything the build starts.
    assert not Platform(frozen=False, environ={'_VIRTAAL_BUNDLED_SPELLING': '1'}).bundles_spelling


def test_install_method_windows_installer():
    p = Platform(os_name='nt', sys_platform='win32', frozen=True, environ={})
    assert p.install_method() == 'Windows installer'


def test_install_method_macos_dmg():
    p = Platform(os_name='posix', sys_platform='darwin', frozen=True, environ={})
    assert p.install_method() == 'macOS .dmg'


def test_install_method_flatpak_takes_priority_over_frozen():
    p = Platform(
        os_name='posix',
        sys_platform='linux',
        frozen=True,
        environ={'FLATPAK_ID': 'org.translate.Virtaal'},
    )
    assert p.install_method() == 'Flatpak'


def test_install_method_appimage():
    p = Platform(
        os_name='posix',
        sys_platform='linux',
        frozen=True,
        environ={'APPIMAGE': '/home/u/Virtaal-linux-x86_64.AppImage'},
    )
    assert p.install_method() == 'AppImage'


def test_install_method_unknown_for_a_plain_source_checkout():
    p = Platform(os_name='posix', sys_platform='linux', frozen=False, environ={})
    assert p.install_method() is None


def test_use_app_name_in_title_windows():
    p = Platform(os_name='nt', sys_platform='win32', frozen=False)
    assert p.use_app_name_in_title()
    p = Platform(os_name='nt', sys_platform='win32', frozen=True)
    assert p.use_app_name_in_title()


def test_use_app_name_in_title_mac_dev_mode():
    # Dev-mode diagnostic aid: no bundle to name the process "Virtaal"
    # from, so it shows as bare "Python" in the Dock/Cmd-Tab otherwise.
    p = Platform(os_name='posix', sys_platform='darwin', frozen=False)
    assert p.use_app_name_in_title()


def test_use_app_name_in_title_mac_frozen():
    # A real .app bundle already identifies itself as "Virtaal".
    p = Platform(os_name='posix', sys_platform='darwin', frozen=True)
    assert not p.use_app_name_in_title()


def test_use_app_name_in_title_linux():
    p = Platform(os_name='posix', sys_platform='linux', frozen=False)
    assert not p.use_app_name_in_title()
    p = Platform(os_name='posix', sys_platform='linux', frozen=True)
    assert not p.use_app_name_in_title()


# build_type() / ci_name() #


def test_build_type_flatpak():
    assert (
        Platform(frozen=False, environ={'FLATPAK_ID': 'io.github.translate.Virtaal'}).build_type()
        == 'flatpak'
    )


def test_build_type_frozen():
    assert Platform(frozen=True, environ={}).build_type() == 'frozen'


def test_build_type_source_in_a_git_checkout_or_worktree(tmp_path):
    (tmp_path / 'clone').mkdir()
    (tmp_path / 'clone' / '.git').mkdir()
    (tmp_path / 'worktree').mkdir()
    (tmp_path / 'worktree' / '.git').write_text('gitdir: elsewhere')
    p = Platform(frozen=False, environ={})

    assert p.build_type(checkout_dir=str(tmp_path / 'clone')) == 'source'
    assert p.build_type(checkout_dir=str(tmp_path / 'worktree')) == 'source'


def test_build_type_installed_outside_a_checkout(tmp_path):
    assert Platform(frozen=False, environ={}).build_type(checkout_dir=str(tmp_path)) == 'installed'


def test_build_type_of_this_checkout_is_source():
    assert Platform(frozen=False, environ={}).build_type() == 'source'


@pytest.mark.parametrize(
    'environ, expected',
    [
        ({'GITHUB_ACTIONS': 'true', 'CI': 'true'}, 'github-actions'),
        ({'CI': 'true'}, 'ci'),
        ({'CI': '1'}, 'ci'),
        ({'CI': 'false'}, None),
        ({}, None),
    ],
)
def test_ci_name(environ, expected):
    assert Platform(environ=environ).ci_name() == expected


@pytest.mark.parametrize(
    'environ, expected',
    [
        ({'VIRTAAL_TEST_INSTANCE': '1'}, True),
        ({'VIRTAAL_TEST_INSTANCE': ''}, False),
        ({}, False),
    ],
)
def test_is_test_instance(environ, expected):
    assert Platform(environ=environ).is_test_instance() is expected
