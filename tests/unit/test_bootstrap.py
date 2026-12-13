import logging

import pytest

import jubilant

from . import mocks


def test_defaults(run: mocks.Run):
    run.handle(['juju', 'bootstrap', 'lxd', 'my-controller', '--no-switch'])
    juju = jubilant.Juju()

    juju.bootstrap('lxd', 'my-controller')
    assert juju.model is None  # ensure self.model hasn't changed


def test_all_args(run: mocks.Run):
    run.handle([
        'juju',
        'bootstrap',
        'lxd',
        'my-lxd-controller',
        '--no-switch',
        '--bootstrap-base',
        'ubuntu@22.04',
        '--bootstrap-constraints',
        'mem=8G',
        '--bootstrap-constraints',
        'tags=juju',
        '--bootstrap-constraints',
        'is_test=true',
        '--config',
        'foo=bar',
        '--config',
        'baz=qux',
        '--constraints',
        'mem=8G',
        '--constraints',
        'arch=amd64',
        '--constraints',
        'another_bool=false',
        '--credential',
        'my-credential',
        '--force',
        '--model-default',
        'foo=bar',
        '--storage-pool',
        'name=my-pool',
        '--storage-pool',
        'type=lxd',
        '--to',
        'lxd:1',
        '--metadata-source',
        '/path/to/metadata',
    ])
    juju = jubilant.Juju()

    juju.bootstrap(
        'lxd',
        'my-lxd-controller',
        bootstrap_base='ubuntu@22.04',
        bootstrap_constraints={'mem': '8G', 'tags': 'juju', 'is_test': True},
        config={'foo': 'bar', 'baz': 'qux'},
        constraints={'mem': '8G', 'arch': 'amd64', 'another_bool': False},
        credential='my-credential',
        force=True,
        model_defaults={'foo': 'bar'},
        storage_pool={'name': 'my-pool', 'type': 'lxd'},
        metadata_source='/path/to/metadata',
        to='lxd:1',
    )


def test_logs_output(run: mocks.Run, caplog: pytest.LogCaptureFixture):
    # The trailing new line follows the output of juju bootstrap command.
    # Jubilant should strip any newlines before logging it.
    output = """Bootstrap complete, controller "mycontrolller" is now available
Controller machines are in the "controller" model

Now you can run
    juju add-model <model-name>
to create a new model to deploy workloads.
"""
    run.handle(['juju', 'bootstrap', 'lxd', 'mycontroller', '--no-switch'], stderr=output)
    juju = jubilant.Juju()
    caplog.set_level(logging.INFO, logger='jubilant')

    juju.bootstrap('lxd', 'mycontroller')

    logs = [r for r in caplog.records if r.msg.startswith('bootstrap output:')]
    assert len(logs) == 1
    assert logs[0].getMessage() == 'bootstrap output:\n' + output.strip()


def test_list_args(run: mocks.Run):
    run.handle(['juju', 'bootstrap', 'lxd', 'myctrl', '--no-switch', '--to', 'to1,to2'])
    juju = jubilant.Juju()

    juju.bootstrap('lxd', 'myctrl', to=['to1', 'to2'])
