from __future__ import annotations

import pathlib
import tempfile

import pytest

import jubilant

from . import helpers


@pytest.fixture(scope='module', autouse=True)
def setup(juju: jubilant.Juju):
    juju.deploy(helpers.find_charm('testdb'))
    juju.wait(
        lambda status: status.apps['testdb'].units['testdb/0'].workload_status.current == 'unknown'
    )


def test_run_success(juju: jubilant.Juju):
    juju.config('testdb', {'testoption': 'foobar'})

    task = juju.run('testdb/0', 'do-thing', {'param1': 'value1'})
    assert task.success
    assert task.return_code == 0
    assert task.results == {
        'config': {'testoption': 'foobar'},
        'params': {'param1': 'value1'},
        'thingy': 'foo',
    }


def test_run_leader(juju: jubilant.Juju):
    task = juju.run('testdb/leader', 'do-thing', {'param2': 'value2'})
    assert task.success
    assert task.results == {
        'config': {'testoption': 'foobar'},
        'params': {'param2': 'value2'},
        'thingy': 'foo',
    }


def test_run_error(juju: jubilant.Juju):
    with pytest.raises(jubilant.TaskError) as excinfo:
        juju.run('testdb/0', 'do-thing', {'error': 'ERR'})
    task = excinfo.value.task
    assert not task.success
    assert task.status == 'failed'
    assert task.return_code == 0  # return_code is 0 even if action fails
    assert task.message == 'failed with error: ERR'


def test_run_exception(juju: jubilant.Juju):
    with pytest.raises(jubilant.TaskError) as excinfo:
        juju.run('testdb/0', 'do-thing', {'exception': 'EXC'})
    task = excinfo.value.task
    assert not task.success
    assert task.status == 'failed'
    assert task.return_code != 0
    assert 'EXC' in task.stderr


def test_run_timeout(juju: jubilant.Juju):
    with pytest.raises(TimeoutError):
        juju.run('testdb/0', 'do-thing', wait=0.001)


def test_run_action_not_defined(juju: jubilant.Juju):
    with pytest.raises(ValueError):
        juju.run('testdb/0', 'action-not-defined')


def test_run_unit_not_found(juju: jubilant.Juju):
    with pytest.raises(ValueError):
        juju.run('testdb/42', 'do-thing')


def test_exec_success(juju: jubilant.Juju):
    task = juju.exec('echo foo', unit='testdb/0')
    assert task.success
    assert task.return_code == 0
    assert task.stdout == 'foo\n'
    assert task.stderr == ''

    task = juju.exec('echo', 'bar', 'baz', unit='testdb/0')
    assert task.success
    assert task.stdout == 'bar baz\n'


def test_exec_leader(juju: jubilant.Juju):
    task = juju.exec('echo foo', unit='testdb/leader')
    assert task.success
    assert task.stdout == 'foo\n'


def test_exec_error(juju: jubilant.Juju):
    with pytest.raises(jubilant.TaskError) as excinfo:
        juju.exec('sleep x', unit='testdb/0')
    task = excinfo.value.task
    assert not task.success
    assert task.stdout == ''
    assert 'invalid time' in task.stderr


def test_exec_timeout(juju: jubilant.Juju):
    with pytest.raises(TimeoutError):
        juju.exec('sleep 1', unit='testdb/0', wait=0.001)


def test_exec_unit_not_found(juju: jubilant.Juju):
    with pytest.raises(ValueError):
        juju.exec('echo foo', unit='testdb/42')


def test_exec_error_machine_on_k8s(juju: jubilant.Juju):
    with pytest.raises(jubilant.CLIError):
        juju.exec('echo foo', machine=0)


def test_ssh(juju: jubilant.Juju, ssh_key: str | None):
    # The 'testdb' charm doesn't have any containers, so use 'snappass-test'.
    juju.deploy('snappass-test')
    juju.wait(lambda status: jubilant.all_active(status, 'snappass-test'))

    output = juju.ssh('snappass-test/0', 'ls', '/charm/containers', ssh_key=ssh_key)
    assert output.split() == ['redis', 'snappass']
    output = juju.ssh(
        'snappass-test/0', 'ls', '/charm/container', container='snappass', ssh_key=ssh_key
    )
    assert 'pebble' in output.split()
    output = juju.ssh(
        'snappass-test/0', 'ls', '/charm/container', container='redis', ssh_key=ssh_key
    )
    assert 'pebble' in output.split()


def test_scp(juju: jubilant.Juju, ssh_key: str | None, tmp_path: pathlib.Path):
    charm_path = tmp_path / 'charm.py'
    juju.scp(
        'snappass-test/0:agents/unit-snappass-test-0/charm/src/charm.py',
        charm_path,
        ssh_key=ssh_key,
    )
    charm_src = charm_path.read_text()
    assert 'class Snappass' in charm_src

    passwd_path = tmp_path / 'passwd'
    juju.scp('snappass-test/0:/etc/passwd', passwd_path, container='redis', ssh_key=ssh_key)
    passwd = passwd_path.read_text()
    assert 'redis:' in passwd

    # Remote file into an existing local directory, which scp copies into
    existing_dir = tmp_path / 'existing'
    existing_dir.mkdir()
    juju.scp('snappass-test/0:/etc/passwd', existing_dir, container='redis', ssh_key=ssh_key)
    assert 'redis:' in (existing_dir / 'passwd').read_text()

    # Test a round trip
    with tempfile.NamedTemporaryFile('w+') as fsrc, tempfile.NamedTemporaryFile('w+') as fdst:
        fsrc.write('roundtrip')
        fsrc.flush()
        juju.scp(fsrc.name, 'snappass-test/0:/tmp/roundtrip.py', ssh_key=ssh_key)
        juju.scp('snappass-test/0:/tmp/roundtrip.py', fdst.name, ssh_key=ssh_key)
        assert pathlib.Path(fdst.name).read_text() == 'roundtrip'


def test_ssh_direct(juju: jubilant.Juju, juju_version: jubilant.Version):
    if juju_version.tuple < (4, 1, 0):
        pytest.skip('--direct requires the Juju 4.1 CLI or later')

    # On K8s, --direct goes through the Kubernetes API rather than the controller's
    # SSH server, so unlike the other ssh tests this one doesn't need ssh_key.
    output = juju.ssh(
        'snappass-test/0', 'ls', '/charm/container', container='snappass', direct=True
    )
    assert 'pebble' in output.split()


def test_scp_direct(juju: jubilant.Juju, juju_version: jubilant.Version, tmp_path: pathlib.Path):
    if juju_version.tuple < (4, 1, 0):
        pytest.skip('--direct requires the Juju 4.1 CLI or later')

    # On K8s, --direct goes through the Kubernetes API rather than the controller's
    # SSH server, so unlike the other ssh tests this one doesn't need ssh_key.
    juju.scp('snappass-test/0:/etc/passwd', tmp_path / 'passwd', container='redis', direct=True)
    assert 'redis:' in (tmp_path / 'passwd').read_text()


def test_cli_input(juju: jubilant.Juju, ssh_key: str | None):
    key_args = ['--ssh-key', ssh_key] if ssh_key is not None else []
    stdout = juju.cli('ssh', *key_args, '--container', 'charm', 'testdb/0', 'cat', stdin='foo')
    assert stdout == 'foo'
