from __future__ import annotations

import os
import pathlib

import pytest

import jubilant


def test_init_defaults():
    juju = jubilant.Juju()

    assert juju.model is None
    assert juju.wait_timeout is not None  # don't test the exact value of the default
    assert juju.cli_binary == 'juju'


def test_init_args():
    juju = jubilant.Juju(model='m', wait_timeout=7, cli_binary='/bin/juju3')

    assert juju.model == 'm'
    assert juju.wait_timeout == 7
    assert juju.cli_binary == '/bin/juju3'


def test_init_args_controller():
    juju = jubilant.Juju(model='ctl:m', wait_timeout=7, cli_binary='/bin/juju3')

    assert juju.model == 'ctl:m'
    assert juju.wait_timeout == 7
    assert juju.cli_binary == '/bin/juju3'


def test_repr_args():
    juju = jubilant.Juju(model='m', wait_timeout=7, cli_binary='/bin/juju3')

    assert repr(juju) == "Juju(model='m', wait_timeout=7, cli_binary='/bin/juju3')"


def test_method_order():
    # We like to keep the methods in alphabetical order, so we don't have to think
    # about where to put each new method. Test that we've done that.
    method_linenos = {
        k: v.__code__.co_firstlineno
        for k, v in jubilant.Juju.__dict__.items()
        if not k.startswith('_') and callable(v)
    }
    sorted_by_alpha = sorted(method_linenos)
    sorted_by_lines = sorted(method_linenos, key=lambda k: method_linenos[k])
    assert sorted_by_lines == sorted_by_alpha, 'Please keep Juju methods in alphabetical order'


def test_default_tempdir():
    juju = jubilant.Juju()

    assert 'snap' not in juju._temp_dir


def test_snap_tempdir(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr('shutil.which', lambda _: '/snap/bin/juju')  # type: ignore
    juju = jubilant.Juju()

    assert 'snap' in juju._temp_dir


@pytest.mark.parametrize(
    'which,link,snap_name',
    [
        ('/snap/bin/juju', '/usr/bin/snap', 'juju'),
        ('/snap/bin/juju_3', '/usr/bin/snap', 'juju_3'),
        ('/snap/bin/juju_3.fetch-oci', '/usr/bin/snap', 'juju_3'),
        ('/snap/bin/j3', 'juju_3', 'juju_3'),
        ('/snap/bin/j3', 'juju_3.juju', 'juju_3'),
        ('/snap/bin/juju', None, 'juju'),
    ],
)
def test_snap_tempdir_instance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    which: str,
    link: str | None,
    snap_name: str,
):
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setattr('shutil.which', lambda _: which)  # type: ignore
    monkeypatch.setattr('os.path.islink', lambda path: link is not None and path == which)  # type: ignore
    monkeypatch.setattr('os.readlink', lambda _: link)  # type: ignore
    juju = jubilant.Juju(cli_binary=which)

    assert juju._temp_dir == os.path.join(str(tmp_path), 'snap', snap_name, 'common')
    assert os.path.isdir(juju._temp_dir)
