from __future__ import annotations

import contextlib
import functools
import json
import logging
import os
import pathlib
import shlex
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Generator, Iterable, Mapping
from typing import Any, Literal, overload

from . import _pretty, _yaml
from ._task import Task
from ._version import Version
from .modeltypes import ModelInfo
from .secrettypes import RevealedSecret, Secret, SecretURI
from .statustypes import Status, StatusInfo
from .unittypes import UnitInfo

logger = logging.getLogger('jubilant')
logger_wait = logging.getLogger('jubilant.wait')


class CLIError(subprocess.CalledProcessError):
    """Subclass of ``CalledProcessError`` that includes stdout and stderr in the ``__str__``."""

    def __str__(self) -> str:
        s = super().__str__()
        if self.stdout:
            s += '\nStdout:\n' + self.stdout
        if self.stderr:
            s += '\nStderr:\n' + self.stderr
        return s


class WaitError(Exception):
    """Raised when :meth:`Juju.wait`'s *error* callable returns ``True``."""


ConfigValue = bool | int | float | str | SecretURI
"""The possible types a charm config value can be."""

ConstraintValue = bool | int | float | str
"""The possible types a constraint value can be (model, bootstrap or deployment constraint)."""


class Juju:
    """Instantiate this class to run Juju commands.

    Most methods directly call a single Juju CLI command. If a CLI command doesn't yet exist as a
    method, use :meth:`cli`.

    Example::

        juju = jubilant.Juju()
        juju.deploy('snappass-test')

    Args:
        model: If specified, operate on this Juju model, otherwise use the current Juju model.
            The model name is passed through to the Juju CLI unchanged, so the full
            ``[<controller>:][<user>/]<model>`` form is accepted: Prefix the name with
            ``<user>/`` to operate on another user's model on the current controller. Prefix the
            name with ``<controller>:`` to operate on a model in another controller. For example,
            ``alice/my-model`` or ``mycontroller:alice/my-model``.
        wait_timeout: The default timeout for :meth:`wait` (in seconds) if that method's *timeout*
            parameter is not specified.
        cli_binary: Path to the Juju CLI binary. If not specified, uses ``juju`` and assumes it is
            in the PATH.
    """

    model: str | None
    """If not None, operate on this Juju model, otherwise use the current Juju model.

    The model name is passed through to the Juju CLI unchanged, so the full
    ``[<controller>:][<user>/]<model>`` form is accepted. Prefix the name with ``<user>/`` to
    operate on another user's model on the current controller; prefix it with ``<controller>:``
    to operate on a model in another controller. For example::

        juju = jubilant.Juju(model='alice/my-model')
        juju = jubilant.Juju(model='mycontroller:my-model')
        juju = jubilant.Juju(model='mycontroller:alice/my-model')
    """

    wait_timeout: float
    """The default timeout for :meth:`wait` (in seconds) if that method's *timeout* parameter is
    not specified.
    """

    cli_binary: str
    """Path to the Juju CLI binary. If None, uses ``juju`` and assumes it is in the PATH."""

    def __init__(
        self,
        *,
        model: str | None = None,
        wait_timeout: float = 3 * 60.0,
        cli_binary: str | pathlib.Path | None = None,
    ):
        self.model = model
        self.wait_timeout = wait_timeout
        self.cli_binary = str(cli_binary or 'juju')

    def __repr__(self) -> str:
        args = [
            f'model={self.model!r}',
            f'wait_timeout={self.wait_timeout}',
            f'cli_binary={self.cli_binary!r}',
        ]
        return f'Juju({", ".join(args)})'

    # Keep the public methods in alphabetical order, so we don't have to think
    # about where to put each new method.

    @overload
    def add_cloud(
        self,
        cloud: str,
        definition: str | pathlib.Path | Mapping[str, Any],
        *,
        client: Literal[True],
        controller: str | None = None,
        credential: str | None = None,
        force: bool = False,
        target_controller: str | None = None,
    ) -> None: ...

    @overload
    def add_cloud(
        self,
        cloud: str,
        definition: str | pathlib.Path | Mapping[str, Any],
        *,
        client: bool = False,
        controller: str,
        credential: str | None = None,
        force: bool = False,
        target_controller: str | None = None,
    ) -> None: ...

    def add_cloud(
        self,
        cloud: str,
        definition: str | pathlib.Path | Mapping[str, Any],
        *,
        client: bool = False,
        controller: str | None = None,
        credential: str | None = None,
        force: bool = False,
        target_controller: str | None = None,
    ) -> None:
        """Add a cloud definition to a controller or to a client (or both).

        Args:
            cloud: Name for the cloud.
            definition: A YAML file or a mapping containing the cloud definition.
            client: If true, save the cloud to the client for use with future controllers.
                You must specify ``client=True`` or provide *controller* (or both).
            controller: If specified, save the cloud to the named controller.
            credential: Credential to use for the new cloud.
            force: If true, force add cloud to the controller, bypassing checks.
            target_controller: Name of a JAAS managed controller to add the cloud to.
        """
        if not client and controller is None:
            raise TypeError('"client" must be true or "controller" must be specified (or both)')

        args = ['add-cloud', cloud]

        if client:
            args.append('--client')
        if controller is not None:
            args.extend(['--controller', controller])
        if credential is not None:
            args.extend(['--credential', credential])
        if force:
            args.append('--force')
        if target_controller is not None:
            args.extend(['--target-controller', target_controller])

        if isinstance(definition, (str, pathlib.Path)):
            with self._path_for_juju(definition) as definition_path:
                args.extend(['--file', definition_path])
                self.cli(*args, include_model=False)
        else:
            with tempfile.NamedTemporaryFile('w+', dir=self._temp_dir) as temp_file:
                _yaml.safe_dump(definition, temp_file)
                temp_file.flush()
                args.extend(['--file', temp_file.name])
                self.cli(*args, include_model=False)

    @overload
    def add_credential(
        self,
        cloud: str,
        credential: str | pathlib.Path | Mapping[str, Any],
        *,
        client: Literal[True],
        controller: None = None,
        region: str | None = None,
    ) -> None: ...

    @overload
    def add_credential(
        self,
        cloud: str,
        credential: str | pathlib.Path | Mapping[str, Any],
        *,
        client: bool = False,
        controller: str,
        region: str | None = None,
    ) -> None: ...

    def add_credential(
        self,
        cloud: str,
        credential: str | pathlib.Path | Mapping[str, Any],
        *,
        client: bool = False,
        controller: str | None = None,
        region: str | None = None,
    ) -> None:
        """Add a credential for a cloud.

        Args:
            cloud: Name of the cloud to add credentials for.
            credential: Path to a YAML file containing credential to add, or a mapping
                representing the parsed credential YAML (``{'credentials': ...}``).
                If Juju is installed as a snap, the file is copied to a directory that
                Juju can read, so a missing file (or a directory, or a literal ``~/...``
                path) raises :class:`FileNotFoundError` or :class:`IsADirectoryError`
                rather than :class:`CLIError`. Files that the credential refers to, such
                as certificates, aren't copied, so they must be readable by snap Juju
                (not in ``/tmp``, for example).
            client: Set to true to save credentials on the client, meaning controllers
                created later will have access to them. You must specify ``client=True``
                or provide *controller* (or both).
            controller: If specified, save credentials to the named controller.
            region: Cloud region that the credential is valid for.
        """
        if not client and controller is None:
            raise TypeError('"client" must be true or "controller" must be specified (or both)')

        args = ['add-credential', cloud]

        if client:
            args.append('--client')
        if controller is not None:
            args.extend(['--controller', controller])
        if region is not None:
            args.extend(['--region', region])

        if isinstance(credential, (str, pathlib.Path)):
            with self._path_for_juju(credential) as credential_path:
                args.extend(['--file', credential_path])
                self.cli(*args, include_model=False)
        else:
            with tempfile.NamedTemporaryFile('w+', dir=self._temp_dir) as temp_file:
                _yaml.safe_dump(credential, temp_file)
                temp_file.flush()
                args.extend(['--file', temp_file.name])
                self.cli(*args, include_model=False)

    def add_machine(
        self,
        target: str | None = None,
        *,
        base: str | None = None,
        constraints: Mapping[str, ConstraintValue] | None = None,
        disks: str | Iterable[str] | None = None,
        num_machines: int = 1,
        private_key: str | pathlib.Path | None = None,
        public_key: str | pathlib.Path | None = None,
    ) -> None:
        """Allocate a machine to the model. Unavailable in Kubernetes clouds.

        Args:
            target: Address of a network-accessible computer to allocate as a machine, or a
                placement directive for a new machine. Examples: ``ssh:user@10.10.0.3`` allocates
                the specified computer. ``lxd:25`` allocates a new LXD container on machine 25.
                ``lxd`` allocates a new LXD container on a new machine instance, resulting in two
                additional machines. If not specified, a new machine instance is allocated.
            base: Operating system base to install on the new machine(s), for example,
                ``'ubuntu@22.04'``.
            constraints: Machine constraints to overwrite those available from
                :meth:`model_constraints` and provider's defaults, for example,
                ``{'mem': '8G', 'cores': 4}``.
            disks: Storage directives for disks to attach to the machine(s), for
                example, ``'ebs,1T,2'``.
            num_machines: Number of machines to add.
            private_key: Path to the private key to use during the connection.
            public_key: Path to the public key to add to the remote authorized keys.
        """
        args = ['add-machine']
        if target is not None:
            args.append(target)
        if base is not None:
            args.extend(['--base', base])
        if constraints is not None:
            for k, v in constraints.items():
                args.extend(['--constraints', _format_config(k, v)])
        if disks is not None:
            if isinstance(disks, str):
                args.extend(['--disks', disks])
            else:
                args.extend(['--disks', ' '.join(disks)])
        if num_machines != 1:
            args.extend(['-n', str(num_machines)])

        private_ctx = (
            self._path_for_juju(private_key)
            if private_key is not None
            else contextlib.nullcontext()
        )
        public_ctx = (
            self._path_for_juju(public_key) if public_key is not None else contextlib.nullcontext()
        )
        with private_ctx as private_path, public_ctx as public_path:
            if private_path is not None:
                args.extend(['--private-key', private_path])
            if public_path is not None:
                args.extend(['--public-key', public_path])
            self.cli(*args)

    def add_model(
        self,
        model: str,
        cloud: str | None = None,
        *,
        controller: str | None = None,
        config: Mapping[str, ConfigValue] | None = None,
        credential: str | None = None,
    ) -> None:
        """Add a named model and set this instance's model to it.

        To avoid interfering with CLI users, this won't switch the Juju CLI to the
        newly-created model. However, because :attr:`model` is set to the name of the new
        model, all subsequent operations on this instance will use the new model.

        Args:
            model: Name of model to add. Unlike :attr:`model` and most other
                methods, this is **not** the ``[<controller>:][<user>/]<model>``
                form: Juju's ``add-model`` only accepts a bare model name
                (lowercase letters, digits, and hyphens). To add a model on a
                different controller, pass *controller*; you cannot add a model
                owned by another user.
            cloud: Name of cloud or region (or cloud/region) to use for the model.
            controller: Name of controller to operate in. If not specified, use the current
                controller.
            config: Model configuration as key-value pairs, for example,
                ``{'image-stream': 'daily'}``.
            credential: Name of cloud credential to use for the model.
        """
        args = ['add-model', '--no-switch', model]

        if cloud is not None:
            args.append(cloud)

        if controller is None:
            model_name = model
        else:
            args.extend(['--controller', controller])
            model_name = f'{controller}:{model}'
        if config is not None:
            for k, v in config.items():
                args.extend(['--config', _format_config(k, v)])
        if credential is not None:
            args.extend(['--credential', credential])

        self.cli(*args, include_model=False)
        self.model = model_name

    def add_secret(
        self,
        name: str,
        content: Mapping[str, str],
        *,
        info: str | None = None,
    ) -> SecretURI:
        """Add a new named secret and return its secret URI.

        Args:
            name: Name for the secret.
            content: Key-value pairs that represent the secret content, for example
                ``{'password': 'hunter2'}``.
            info: Description for the secret.
        """
        args = ['add-secret', name]
        if info is not None:
            args.extend(['--info', info])

        with tempfile.NamedTemporaryFile('w+', dir=self._temp_dir) as file:
            _yaml.safe_dump(content, file)
            file.flush()
            args.extend(['--file', file.name])
            output = self.cli(*args)

        return SecretURI(output.strip())

    def add_ssh_key(self, *keys: str) -> None:
        """Add one or more SSH keys to the model.

        The SSH keys are added to all current and future machines in the model.

        Args:
            keys: SSH public key or keys to add. Each key should be the full
                SSH public key string (for example, ``ssh-rsa AAAAB3... user@host``).
        """
        self.cli('add-ssh-key', *keys)

    def add_unit(
        self,
        app: str,
        *,
        attach_storage: str | Iterable[str] | None = None,
        num_units: int = 1,
        to: str | Iterable[str] | None = None,
    ) -> None:
        """Add one or more units to a deployed application.

        Args:
            app: Name of application to add units to.
            attach_storage: Existing storage(s) to attach to the deployed unit, for example,
                ``foo/0`` or ``mydisk/1``. Not available for Kubernetes models.
            num_units: Number of units to add.
            to: Machine or container to deploy the unit in (bypasses constraints). For example,
                to deploy to a new LXD container on machine 25, use ``lxd:25``.
        """
        args = ['add-unit', app]

        if attach_storage:
            if isinstance(attach_storage, str):
                args.extend(['--attach-storage', attach_storage])
            else:
                args.extend(['--attach-storage', ','.join(attach_storage)])
        if num_units != 1:
            args.extend(['--num-units', str(num_units)])
        if to:
            if isinstance(to, str):
                args.extend(['--to', to])
            else:
                args.extend(['--to', ','.join(to)])

        self.cli(*args)

    def bootstrap(
        self,
        cloud: str,
        controller: str,
        *,
        bootstrap_base: str | None = None,
        bootstrap_constraints: Mapping[str, ConstraintValue] | None = None,
        config: Mapping[str, ConfigValue] | None = None,
        constraints: Mapping[str, ConstraintValue] | None = None,
        credential: str | None = None,
        metadata_source: str | None = None,
        force: bool = False,
        model_defaults: Mapping[str, ConfigValue] | None = None,
        storage_pool: Mapping[str, str] | None = None,
        to: str | Iterable[str] | None = None,
    ) -> None:
        """Bootstrap a controller on a cloud environment.

        To avoid interfering with CLI users, this does not switch the Juju CLI
        to the newly-created controller. In addition, ``self.model`` is not updated.

        If you want to create a new controller with a model, use :meth:`add_model`
        after calling this method, which will set ``self.model`` for future commands::

            juju = jubilant.Juju()
            juju.bootstrap('lxd', 'myctrl')
            juju.add_model('mymodel', controller='myctrl')
            # self.model will be 'myctrl:mymodel' here

        Args:
            cloud: Name of cloud to bootstrap on. Initialization consists of creating a
                "controller" model and provisioning a machine to act as controller.
            controller: Name for the controller.
            bootstrap_base: Specify the base of the bootstrap machine, for example
                ``"24.04"``.
            bootstrap_constraints: Specify bootstrap machine constraints, for example,
                ``{'mem': '8G'}``. If used, its values will also apply to any future
                controllers provisioned for high availability (HA).
            config: Controller configuration options. Model config keys only affect the
                controller model.
            constraints: Set model constraints, for example, ``{'mem': '8G', 'cores': '4'}``.
                If used, its values will be set as the default constraints for all future
                workload machines in the model, exactly as if the constraints were set with
                ``juju set-model-constraints``.
            credential: Name of cloud credential to use when bootstrapping.
            metadata_source: Local path to use as agent and/or image metadata source.
            force: If true, allow bypassing of checks such as supported bases.
            model_defaults: Configuration options to set for all models.
            storage_pool: Options for an initial storage pool as key-value pairs. ``name``
                and ``type`` are required, plus any additional attributes.
            to: Placement directive indicating an instance to bootstrap.
        """
        args = ['bootstrap', cloud, controller, '--no-switch']
        if bootstrap_base is not None:
            args.extend(['--bootstrap-base', bootstrap_base])
        if bootstrap_constraints is not None:
            for k, v in bootstrap_constraints.items():
                args.extend(['--bootstrap-constraints', _format_config(k, v)])
        if config is not None:
            for k, v in config.items():
                args.extend(['--config', _format_config(k, v)])
        if constraints is not None:
            for k, v in constraints.items():
                args.extend(['--constraints', _format_config(k, v)])
        if credential is not None:
            args.extend(['--credential', credential])
        if force:
            args.append('--force')
        if model_defaults is not None:
            for k, v in model_defaults.items():
                args.extend(['--model-default', _format_config(k, v)])
        if storage_pool is not None:
            for k, v in storage_pool.items():
                args.extend(['--storage-pool', f'{k}={v}'])
        if to is not None:
            if isinstance(to, str):
                args.extend(['--to', to])
            else:
                args.extend(['--to', ','.join(to)])
        if metadata_source is not None:
            args.extend(['--metadata-source', metadata_source])

        _, stderr = self._cli(*args, include_model=False)
        logger.info('bootstrap output:\n%s', stderr.strip())

    def cli(self, *args: str, include_model: bool = True, stdin: str | None = None) -> str:
        """Run a Juju CLI command and return its standard output.

        Args:
            args: Command-line arguments (excluding ``juju``).
            include_model: If true and :attr:`model` is set, insert the ``--model`` argument
                after the first argument in *args*.
            stdin: Standard input to send to the process, if any.
        """
        stdout, _ = self._cli(*args, include_model=include_model, stdin=stdin)
        return stdout

    def _cli(
        self,
        *args: str,
        include_model: bool = True,
        stdin: str | None = None,
        log: bool = True,
        timeout: float | None = None,
    ) -> tuple[str, str]:
        """Run a Juju CLI command and return its standard output and standard error."""
        if include_model and self.model is not None:
            args = (args[0], '--model', self.model, *args[1:])
        if log:
            logger.info('cli: juju %s', shlex.join(args))
        try:
            process = subprocess.run(
                [self.cli_binary, *args],
                check=True,
                capture_output=True,
                encoding='utf-8',
                input=stdin,
                timeout=timeout,
            )
        except subprocess.CalledProcessError as e:
            raise CLIError(e.returncode, e.cmd, e.stdout, e.stderr) from None
        return (process.stdout, process.stderr)

    @overload
    def config(self, app: str, *, app_config: bool = False) -> Mapping[str, ConfigValue]: ...

    @overload
    def config(
        self,
        app: str,
        values: Mapping[str, ConfigValue],
        *,
        reset: str | Iterable[str] = (),
    ) -> None: ...

    @overload
    def config(self, app: str, *, reset: str | Iterable[str]) -> None: ...

    def config(
        self,
        app: str,
        values: Mapping[str, ConfigValue] | None = None,
        *,
        app_config: bool = False,
        reset: str | Iterable[str] = (),
    ) -> Mapping[str, ConfigValue] | None:
        """Get or set the configuration of a deployed application.

        If called with only the *app* argument, get the config and return it.

        If called with the *values* or *reset* arguments, set the config values and return None,
        and reset any keys in *reset* to their defaults.

        Args:
            app: Application name to get or set config for.
            values: Mapping of config names to values to set.
            app_config: When getting config, set this to true to get the
                (poorly-named) "application-config" values instead of charm config.
            reset: Key or list of keys to reset to their defaults.
        """
        if values is None and not reset:
            stdout = self.cli('config', '--format', 'json', app)
            outer = json.loads(stdout)
            inner = outer['application-config'] if app_config else outer['settings']
            result = {
                k: SecretURI(v['value']) if v['type'] == 'secret' else v['value']
                for k, v in inner.items()
                if 'value' in v
            }
            return result

        args = ['config', app]
        if values:
            args.extend(_format_config(k, v) for k, v in values.items())
        if reset:
            if not isinstance(reset, str):
                reset = ','.join(reset)
            args.extend(['--reset', reset])

        self.cli(*args)

    def consume(
        self,
        model_and_app: str,
        alias: str | None = None,
        *,
        controller: str | None = None,
        owner: str | None = None,
    ) -> None:
        """Add a remote offer to the model.

        Examples::

            juju.consume('othermodel.mysql', 'sql')
            juju.consume('othermodel.mysql', controller='ctrl2', owner='admin')

        Args:
            model_and_app: Dotted application and model name to consume endpoints from, for example
                ``othermodel.mysql``.
            alias: A local alias for the offer, for use with :meth:`integrate`. Defaults to the
                application name.
            controller: Remote offer's controller. Defaults to the current controller.
            owner: Remote model's owner. Defaults to the user that is currently logged in to the
                controller providing the offer.
        """
        offer_path = model_and_app
        if owner is not None:
            offer_path = f'{owner}/{offer_path}'
        if controller is not None:
            offer_path = f'{controller}:{offer_path}'
        args = ['consume', offer_path]
        if alias is not None:
            args.append(alias)

        self.cli(*args)

    def debug_log(self, *, limit: int = 0) -> str:
        """Return debug log messages from a model.

        For example, to create a pytest fixture which shows the last 1000 log lines if any tests
        fail::

            @pytest.fixture(scope='module')
            def juju(request: pytest.FixtureRequest):
                with jubilant.temp_model() as juju:
                    yield juju  # run the test
                    if request.session.testsfailed:
                        log = juju.debug_log(limit=1000)
                        print(log, end='')

        Args:
            limit: Limit the result to the most recent *limit* lines. Defaults to 0, meaning
                return all lines in the log.
        """
        args = ['debug-log', '--limit', str(limit)]
        return self.cli(*args)

    def deploy(
        self,
        charm: str | pathlib.Path,
        app: str | None = None,
        *,
        attach_storage: str | Iterable[str] | None = None,
        base: str | None = None,
        bind: Mapping[str, str] | str | None = None,
        channel: str | None = None,
        config: Mapping[str, ConfigValue] | None = None,
        constraints: Mapping[str, ConstraintValue] | None = None,
        force: bool = False,
        num_units: int = 1,
        overlays: Iterable[str | pathlib.Path] = (),
        resources: Mapping[str, str] | None = None,
        revision: int | None = None,
        storage: Mapping[str, str] | None = None,
        to: str | Iterable[str] | None = None,
        trust: bool = False,
    ) -> None:
        """Deploy an application or bundle.

        Args:
            charm: Name of charm or bundle to deploy, or path to a local file (must start with
                ``/`` or ``.``).
            app: Custom application name within the model. Defaults to the charm name.
            attach_storage: Existing storage(s) to attach to the deployed unit, for example,
                ``foo/0`` or ``mydisk/1``. Not available for Kubernetes models.
            base: The base on which to deploy, for example, ``ubuntu@22.04``.
            bind: Either a mapping of endpoint-to-space bindings, for example
                ``{'database-peers': 'internal-space'}``, or a single space name, which is
                equivalent to binding all endpoints to that space.
            channel: Channel to use when deploying from Charmhub, for example, ``latest/edge``.
            config: Application configuration as key-value pairs, for example,
                ``{'name': 'My Wiki'}``.
            constraints: Hardware constraints for new machines, for example, ``{'mem': '8G'}``.
            force: If true, bypass checks such as supported bases.
            num_units: Number of units to deploy for principal charms.
            overlays: File paths of bundles to overlay on the primary bundle, applied in order.
            resources: Specify named resources to use for deployment, for example:
                ``{'bin': '/path/to/some/binary'}``.
            revision: Charmhub revision number to deploy.
            storage: Constraints for named storage(s), for example, ``{'data': 'tmpfs,1G'}``.
            to: Machine or container to deploy the unit in (bypasses constraints). For example,
                to deploy to a new LXD container on machine 25, use ``lxd:25``.
            trust: If true, allows charm to run hooks that require access to cloud credentials.
        """
        # Need this check because str is also an iterable of str.
        if isinstance(overlays, str):
            raise TypeError('overlays must be an iterable of str or pathlib.Path, not str')

        with self._deploy_tempdir(charm, resources) as (_charm, resources):
            assert _charm is not None
            args = ['deploy', _charm]

            if app is not None:
                args.append(app)

            if attach_storage:
                if isinstance(attach_storage, str):
                    args.extend(['--attach-storage', attach_storage])
                else:
                    args.extend(['--attach-storage', ','.join(attach_storage)])
            if base is not None:
                args.extend(['--base', base])
            if bind is not None:
                if not isinstance(bind, str):
                    bind = ' '.join(f'{k}={v}' for k, v in bind.items())
                args.extend(['--bind', bind])
            if channel is not None:
                args.extend(['--channel', channel])
            if config is not None:
                for k, v in config.items():
                    args.extend(['--config', _format_config(k, v)])
            if constraints is not None:
                for k, v in constraints.items():
                    args.extend(['--constraints', _format_config(k, v)])
            if force:
                args.append('--force')
            if num_units != 1:
                args.extend(['--num-units', str(num_units)])
            for overlay in overlays:
                args.extend(['--overlay', str(overlay)])
            if resources is not None:
                for k, v in resources.items():
                    args.extend(['--resource', f'{k}={v}'])
            if revision is not None:
                args.extend(['--revision', str(revision)])
            if storage is not None:
                for k, v in storage.items():
                    args.extend(['--storage', f'{k}={v}'])
            if to:
                if isinstance(to, str):
                    args.extend(['--to', to])
                else:
                    args.extend(['--to', ','.join(to)])
            if trust:
                args.append('--trust')

            _, stderr = self._cli(*args)
            logger.info('deploy output:\n%s', stderr.strip())

    def destroy_model(
        self,
        model: str,
        *,
        destroy_storage: bool = False,
        force: bool = False,
        no_wait: bool = False,
        release_storage: bool = False,
        timeout: float | None = None,
    ) -> None:
        """Terminate all machines (or containers) and resources for a model.

        If the given model is this instance's model, also sets this instance's
        :attr:`model` to None.

        Args:
            model: Name of model to destroy. Accepts the full
                ``[<controller>:][<user>/]<model>`` form, for example ``alice/my-model`` or
                ``mycontroller:alice/my-model``.
            destroy_storage: If true, destroy all storage instances in the model.
            force: If true, force model destruction and ignore any errors.
            no_wait: If true, rush through model destruction without waiting for each step
                to complete.
            release_storage: If true, release all storage instances in the model.
                This is mutually exclusive with *destroy_storage*.
            timeout: Maximum time (in seconds) to wait for each step in the model destruction.
                This option can only be used with *force*.
        """
        args = ['destroy-model', model, '--no-prompt']
        if destroy_storage:
            args.append('--destroy-storage')
        if force:
            args.append('--force')
        if no_wait:
            args.append('--no-wait')
        if release_storage:
            args.append('--release-storage')
        if timeout is not None:
            args.extend(['--timeout', f'{timeout}s'])
        self.cli(*args, include_model=False)
        if _same_model(model, self.model):
            self.model = None

    @overload
    def exec(
        self, command: str, *args: str, machine: int | str, wait: float | None = None
    ) -> Task: ...

    @overload
    def exec(self, command: str, *args: str, unit: str, wait: float | None = None) -> Task: ...

    def exec(
        self,
        command: str,
        *args: str,
        machine: int | str | None = None,
        unit: str | None = None,
        wait: float | None = None,
    ) -> Task:
        """Run the command on the remote target specified.

        You must specify either *machine* or *unit*, but not both.

        Note: this method does not support running a command on multiple units
        at once. If you need that, let us know, and we'll consider adding it
        with a new ``exec_multiple`` method or similar.

        Args:
            command: Command to run. Because the command is executed using the shell,
                arguments may also be included here as a single string, for example
                ``juju.exec('echo foo', ...)``.
            args: Arguments of the command.
            machine: ID of machine to run the command on, for example ``0``, ``"0"``,
                or ``"0/lxd/0"``.
            unit: Name of unit to run the command on, for example ``mysql/0`` or ``mysql/leader``.
            wait: Maximum time to wait for command to finish; :class:`TimeoutError` is raised if
                this is reached. Juju's default is to wait 5 minutes.

        Returns:
            The task created to run the command, including logs, failure message, and so on.

        Raises:
            ValueError: if the machine or unit doesn't exist.
            TaskError: if the command failed.
            TimeoutError: if *wait* was specified and the wait time was reached.
        """
        if (machine is not None and unit is not None) or (machine is None and unit is None):
            raise TypeError('must specify "machine" or "unit", but not both')

        cli_args = ['exec', '--format', 'json']
        if machine is not None:
            cli_args.extend(['--machine', str(machine)])
        else:
            assert unit is not None
            cli_args.extend(['--unit', unit])
        if wait is not None:
            cli_args.extend(['--wait', f'{wait}s'])
        cli_args.append('--')
        cli_args.append(command)
        cli_args.extend(args)

        try:
            stdout, stderr = self._cli(*cli_args)
        except CLIError as exc:
            if 'timed out' in exc.stderr:
                msg = f'timed out waiting for command, stderr:\n{exc.stderr}'
                raise TimeoutError(msg) from None
            # The "juju exec" CLI command itself fails if the exec'd command fails.
            if 'task failed' not in exc.stderr:
                raise
            stdout = exc.stdout
            stderr = exc.stderr

        # Command doesn't return any stdout if no units exist.
        results: dict[str, Any] = json.loads(stdout) if stdout.strip() else {}
        if not results:
            raise ValueError(f'error running command, stderr:\n{stderr}')
        # Don't look up results[unit] directly, because if the caller specifies
        # app/leader it is returned as app/N, for example app/0.
        task_dict = next(iter(results.values()))
        task = Task._from_dict(task_dict)
        task.raise_on_failure()
        return task

    def grant_secret(self, identifier: str | SecretURI, app: str | Iterable[str]) -> None:
        """Grant access to a secret for one or more applications.

        Args:
            identifier: The name or URI of the secret to grant access to.
            app: Name or names of applications to grant access to.
        """
        if not isinstance(app, str):
            app = ','.join(app)
        args = ['grant-secret', identifier, app]
        self.cli(*args)

    def integrate(self, app1: str, app2: str, *, via: str | Iterable[str] | None = None) -> None:
        """Integrate two applications, creating a relation between them.

        The order of *app1* and *app2* is not significant. Each of them should
        be in the format ``<application>[:<endpoint>]``. The endpoint is only
        required if there's more than one possible integration between the two
        applications.

        To integrate an application in the current model with an application in
        another model (cross-model), prefix *app1* or *app2* with ``<model>.``.
        To integrate with an application on another controller, *app1* or *app2* must
        be an offer endpoint. See ``juju integrate --help`` for details.

        Args:
            app1: One of the applications (and endpoints) to integrate.
            app2: The other of the applications (and endpoints) to integrate.
            via: Inform the offering side (the remote application) of the
                source of traffic, to enable network ports to be opened. This
                is in CIDR notation, for example ``192.0.2.0/24``.
        """
        args = ['integrate', app1, app2]
        if via:
            if isinstance(via, str):
                args.extend(['--via', via])
            else:
                args.extend(['--via', ','.join(via)])
        self.cli(*args)

    @overload
    def model_config(self) -> Mapping[str, ConfigValue]: ...

    @overload
    def model_config(
        self, values: Mapping[str, ConfigValue], *, reset: str | Iterable[str] = ()
    ) -> None: ...

    @overload
    def model_config(self, *, reset: str | Iterable[str]) -> None: ...

    def model_config(
        self, values: Mapping[str, ConfigValue] | None = None, reset: str | Iterable[str] = ()
    ) -> Mapping[str, ConfigValue] | None:
        """Get or set the configuration of the model.

        If called with no arguments, get the model config and return it.

        If called with the *values* or *reset* arguments, set the model config values and return
        None, and reset any keys in *reset* to their defaults.

        Args:
            values: Mapping of model config names to values to set, for example
                ``{'update-status-hook-interval': '10s'}``.
            reset: Key or list of keys to reset to their defaults.
        """
        if values is None and not reset:
            stdout = self.cli('model-config', '--format', 'json')
            result = json.loads(stdout)
            return {k: v['Value'] for k, v in result.items() if 'Value' in v}

        args = ['model-config']
        if values:
            args.extend(_format_config(k, v) for k, v in values.items())
        if reset:
            if not isinstance(reset, str):
                reset = ','.join(reset)
            args.extend(['--reset', reset])

        self.cli(*args)

    @overload
    def model_constraints(self) -> Mapping[str, ConstraintValue]: ...

    @overload
    def model_constraints(self, constraints: Mapping[str, ConstraintValue]) -> None: ...

    def model_constraints(
        self,
        constraints: Mapping[str, ConstraintValue] | None = None,
    ) -> Mapping[str, ConstraintValue] | None:
        """Get or set machine constraints on a model.

        If called with no arguments, get the model constraints. If called with the
        *constraints* argument, set the model constraints and return None.

        Args:
            constraints: Model constraints to set, for example, ``{'mem': '8G', 'cores': 4}``.
        """
        if constraints is None:
            stdout = self.cli('model-constraints', '--format', 'json')
            return json.loads(stdout)

        args = ['set-model-constraints']
        args.extend(_format_config(k, v) for k, v in constraints.items())
        self.cli(*args)

    def offer(
        self,
        app: str,
        *,
        controller: str | None = None,
        endpoint: str | Iterable[str],
        name: str | None = None,
    ) -> None:
        """Offer application endpoints for use in other models.

        By default, this method uses the model and controller from ``self.model``. If
        ``self.model`` doesn't specify a controller, this method operates on ``self.model`` in the
        current controller. If ``self.model`` isn't set, this method operates on the current model
        in the current controller.

        You can override the default behavior by including a dotted model name in *app*, for
        example ``'mymodel.mysql'``. This method then operates on the specified model in the
        current controller (or the controller specified by *controller*).

        Examples::

            juju.offer('mysql', endpoint='db')

            # These all ignore juju.model
            juju.offer('mymodel.mysql', endpoint='db')
            juju.offer('mymodel.mysql', endpoint=['db', 'log'], name='altname')
            juju.offer('mymodel.mysql', controller='ctl', endpoint='db')

            # Not supported (raises an error)
            juju.offer('mysql', controller='ctl', endpoint='db')

        Args:
            app: Application name to offer endpoints for. If *app* includes a dotted model name,
                this method ignores ``self.model`` when determining the model and controller.
            controller: Name of controller to operate in. Only specify *controller* if *app*
                includes a dotted model name.
            endpoint: Endpoint or endpoints to offer.
            name: Name of the offer. By default, the offer is named after the application.

        Raises:
            ValueError: if you specify *controller* when *app* doesn't include a dotted model name.
        """
        if not isinstance(endpoint, str):
            endpoint = ','.join(endpoint)
        if '.' not in app:
            if controller:
                raise ValueError(
                    'controller is specified when app does not include a dotted model name'
                )
            elif self.model is not None:
                controller_ref, _, model_ref = self.model.rpartition(':')
                app = f'{model_ref}.{app}'
                controller = controller_ref or None
        app_endpoint = f'{app}:{endpoint}'
        args = ['offer', app_endpoint]
        if controller:
            args.extend(['--controller', controller])
        if name is not None:
            args.append(name)

        self.cli(*args, include_model=False)

    def refresh(
        self,
        app: str,
        *,
        base: str | None = None,
        channel: str | None = None,
        config: Mapping[str, ConfigValue] | None = None,
        force: bool = False,
        path: str | pathlib.Path | None = None,
        resources: Mapping[str, str] | None = None,
        revision: int | None = None,
        switch: str | pathlib.Path | None = None,
        storage: Mapping[str, str] | None = None,
        trust: bool = False,
    ) -> None:
        """Refresh (upgrade) an application's charm.

        Args:
            app: Name of application to refresh.
            base: Select a different base than is currently running.
            channel: Channel to use when deploying from Charmhub, for example, ``latest/edge``.
            config: Application configuration as key-value pairs.
            force: If true, bypass checks such as supported bases.
            path: Refresh to a charm located at this path.
            resources: Specify named resources to use for deployment, for example:
                ``{'bin': '/path/to/some/binary'}``.
            revision: Charmhub revision number to deploy.
            switch: Crossgrade to a different charm, given as a Charmhub name or a local
                path, for example, ``'postgresql'``.
            storage: Constraints for named storage(s), for example, ``{'data': 'tmpfs,1G'}``.
            trust: If true, allows charm to run hooks that require access to cloud credentials.
        """
        args = ['refresh', app]

        with self._deploy_tempdir(path if path is not None else switch, resources) as (
            temp_charm,
            resources,
        ):
            if path is not None:
                path = temp_charm
            elif switch is not None:
                switch = temp_charm
            if base is not None:
                args.extend(['--base', base])
            if channel is not None:
                args.extend(['--channel', channel])
            if config is not None:
                for k, v in config.items():
                    args.extend(['--config', _format_config(k, v)])
            if force:
                args.extend(['--force', '--force-base', '--force-units'])
            if path is not None:
                args.extend(['--path', path])
            if resources is not None:
                for k, v in resources.items():
                    args.extend(['--resource', f'{k}={v}'])
            if revision is not None:
                args.extend(['--revision', str(revision)])
            if switch is not None:
                args.extend(['--switch', str(switch)])
            if storage is not None:
                for k, v in storage.items():
                    args.extend(['--storage', f'{k}={v}'])
            if trust:
                args.append('--trust')

            self.cli(*args)

    def remove_application(
        self,
        *app: str,
        destroy_storage: bool = False,
        force: bool = False,
    ) -> None:
        """Remove applications from the model.

        Args:
            app: Name of the application or applications to remove.
            destroy_storage: If true, also destroy storage attached to application units.
            force: Force removal even if an application is in an error state.
        """
        args = ['remove-application', '--no-prompt', *app]

        if destroy_storage:
            args.append('--destroy-storage')
        if force:
            args.append('--force')

        self.cli(*args)

    def remove_relation(self, app1: str, app2: str, *, force: bool = False) -> None:
        """Remove an existing relation between two applications (opposite of :meth:`integrate`).

        The order of *app1* and *app2* is not significant. Each of them should
        be in the format ``<application>[:<endpoint>]``. The endpoint is only
        required if there's more than one possible integration between the two
        applications.

        Args:
            app1: One of the applications (and endpoints) to integrate.
            app2: The other of the applications (and endpoints) to integrate.
            force: Force removal, ignoring operational errors.
        """
        args = ['remove-relation', app1, app2]
        if force:
            args.append('--force')
        self.cli(*args)

    def remove_secret(self, identifier: str | SecretURI, *, revision: int | None = None) -> None:
        """Remove a secret from the model.

        Args:
            identifier: The name or URI of the secret to remove.
            revision: The revision of the secret to remove. If not specified, remove all revisions.
        """
        args = ['remove-secret', identifier]
        if revision is not None:
            args.extend(['--revision', str(revision)])
        self.cli(*args)

    def remove_ssh_key(self, *ids: str) -> None:
        """Remove one or more SSH keys from the model.

        The SSH keys are removed from all machines in the model.

        Args:
            ids: SSH key identifier or identifiers to remove. Each identifier can be
                a key fingerprint (for example,
                ``45:7f:33:2c:10:4e:6c:14:e3:a1:a4:c8:b2:e1:34:b4``), a key comment
                (for example, ``user@host``), or the full SSH public key string.
        """
        self.cli('remove-ssh-key', *ids)

    def remove_unit(
        self,
        *app_or_unit: str,
        destroy_storage: bool = False,
        force: bool = False,
        num_units: int = 0,
    ) -> None:
        """Remove application units from the model.

        Examples::

            # Kubernetes model:
            juju.remove_unit('wordpress', num_units=2)

            # Machine model:
            juju.remove_unit('wordpress/1')
            juju.remove_unit('wordpress/2', 'wordpress/3')

        Args:
            app_or_unit: On machine models, this is the name of the unit or units to remove.
                On Kubernetes models, this is actually the application name (a single string),
                as individual units are not named; you must use *num_units* to remove more than
                one unit on a Kubernetes model.
            destroy_storage: If true, also destroy storage attached to units.
            force: Force removal even if a unit is in an error state.
            num_units: Number of units to remove (Kubernetes models only).
        """
        args = ['remove-unit', '--no-prompt', *app_or_unit]

        if destroy_storage:
            args.append('--destroy-storage')
        if force:
            args.append('--force')
        if num_units:
            if len(app_or_unit) > 1:
                raise TypeError('"app_or_unit" must be a single app name if num_units specified')
            args.extend(['--num-units', str(num_units)])

        self.cli(*args)

    def run(
        self,
        unit: str,
        action: str,
        params: Mapping[str, Any] | None = None,
        *,
        wait: float | None = None,
    ) -> Task:
        """Run an action on the given unit and wait for the result.

        Note: this method does not support running an action on multiple units
        at once. If you need that, let us know, and we'll consider adding it
        with a new ``run_multiple`` method or similar.

        Example::

            juju = jubilant.Juju()
            result = juju.run('mysql/0', 'get-password')
            assert result.results['username'] == 'USER0'

        Args:
            unit: Name of unit to run the action on, for example ``mysql/0`` or
                ``mysql/leader``.
            action: Name of action to run.
            params: Named parameters to pass to the action.
            wait: Maximum time to wait for action to finish; :class:`TimeoutError` is raised if
                this is reached. Juju's default is to wait 60 seconds.

        Returns:
            The task created to run the action, including logs, failure message, and so on.

        Raises:
            ValueError: if the action or the unit doesn't exist.
            TaskError: if the action failed.
            TimeoutError: if *wait* was specified and the wait time was reached.
        """
        args = ['run', '--format', 'json', unit, action]
        if wait is not None:
            args.extend(['--wait', f'{wait}s'])

        with (
            tempfile.NamedTemporaryFile('w+', dir=self._temp_dir)
            if params is not None
            else contextlib.nullcontext()
        ) as params_file:
            # params_file is defined when params is not None
            if params_file is not None:
                _yaml.safe_dump(params, params_file)
                params_file.flush()
                args.extend(['--params', params_file.name])
            try:
                stdout, stderr = self._cli(*args)
            except CLIError as exc:
                if 'timed out' in exc.stderr:
                    msg = f'timed out waiting for action, stderr:\n{exc.stderr}'
                    raise TimeoutError(msg) from None
                # With Juju 4, trying to run an action that is not defined gives an error like:
                # ERROR action "not-defined-action" not defined for unit "unit/0". (not found)
                if '(not found)' in exc.stderr:
                    raise ValueError(
                        f'error running action {action!r}, stderr:\n{exc.stderr}'
                    ) from None
                # The "juju run" CLI command fails if the action has an uncaught exception.
                if 'task failed' not in exc.stderr:
                    raise
                stdout = exc.stdout
                stderr = exc.stderr

            # Command doesn't return any stdout if no units exist.
            results: dict[str, Any] = json.loads(stdout) if stdout.strip() else {}
            if not results:
                raise ValueError(f'error running action {action!r}, stderr:\n{stderr}')
            # Don't look up results[unit] directly, because if the caller specifies
            # app/leader it is returned as app/N, for example app/0.
            task_dict = next(iter(results.values()))
            task = Task._from_dict(task_dict)
            task.raise_on_failure()
            return task

    def scp(
        self,
        source: str | pathlib.Path,
        destination: str | pathlib.Path,
        *,
        container: str | None = None,
        direct: bool = False,
        host_key_checks: bool = True,
        proxy: bool = False,
        scp_options: Iterable[str] = (),
        ssh_key: str | pathlib.Path | None = None,
    ) -> None:
        """Securely transfer files within a model.

        Args:
            source: Source of file, in format ``[[<user>@]<target>:]<path>``.
            destination: Destination for file, in format ``[<user>@]<target>[:<path>]``.
            container: Name of container for Kubernetes charms. Defaults to the charm container.
            direct: Set to true to connect directly to the target rather than through the
                controller's SSH server. Requires the Juju 4.1 CLI or later, where connecting
                through the controller is the default.
            host_key_checks: Set to false to disable host key checking (insecure).
            proxy: Set to true to proxy the connection through the controller machine's
                OpenSSH server. With Juju 4.1 or later, this only applies if *direct* is true.
            scp_options: ``scp`` client options, for example ``['-r', '-C']``.
                From Juju 4.1, ``-i`` doesn't apply to the connection to the controller.
                Use *ssh_key* for that.
            ssh_key: Path to an SSH private key to authenticate with the controller's SSH server.
                The matching public key must be added to the model first, using
                :meth:`add_ssh_key`. Requires Juju 4.1 or later.
        """
        # Need this check because str is also an iterable of str.
        if isinstance(scp_options, str):
            raise TypeError('scp_options must be an iterable of str, not str')

        args = ['scp']
        if container is not None:
            args.extend(['--container', container])
        if direct:
            args.append('--direct')
        if not host_key_checks:
            args.append('--no-host-key-checks')
        if proxy:
            args.append('--proxy')
        if ssh_key is not None:
            args.extend(['--ssh-key', str(ssh_key)])
        args.append('--')
        args.extend(scp_options)

        source = str(source)
        destination = str(destination)
        temp_needed = (':' not in source) != (':' not in destination) and self._juju_is_snap
        if not temp_needed:
            # Simple cases: juju not snap, or local->local, or remote->remote
            args.append(source)
            args.append(destination)
            self.cli(*args)
            return

        with tempfile.TemporaryDirectory(dir=self._temp_dir) as td:
            temp_dir = pathlib.Path(td)
            if ':' not in source:
                # Local source, remote destination
                temp = str(temp_dir / pathlib.PurePath(source).name)
                if pathlib.Path(source).is_dir():
                    shutil.copytree(source, temp)
                else:
                    shutil.copy(source, temp)
                args.append(temp)
                args.append(destination)
                self.cli(*args)
            elif pathlib.Path(destination).is_dir():
                # Remote source, existing local directory. Juju copies files from a Kubernetes
                # container itself and can't copy into a directory, so name the file in the
                # temporary directory. A glob, or a path that doesn't end in a name, needs scp
                # to pick the names, which only works for machines.
                remote_path = source.split(':', 1)[1]
                name = remote_path.rstrip('/').rpartition('/')[2]
                scp_names = name in ('', '.', '..', '~') or any(c in remote_path for c in '*?[')
                args.append(source)
                args.append(str(temp_dir) if scp_names else str(temp_dir / name))
                self.cli(*args)
                # Copy each item, because copytree(temp_dir, ...) would also copy the
                # temporary directory's 0700 permissions to the destination.
                for path in temp_dir.iterdir():
                    target = pathlib.Path(destination) / path.name
                    if path.is_dir():
                        shutil.copytree(path, target, dirs_exist_ok=True)
                    else:
                        shutil.copy(path, target)
            else:
                # Remote source, new local path
                temp = str(temp_dir / '_temp')
                args.append(source)
                args.append(temp)
                self.cli(*args)
                if pathlib.Path(temp).is_dir():
                    shutil.copytree(temp, destination)
                else:
                    shutil.copy(temp, destination)

    def secrets(self, *, owner: str | None = None) -> list[Secret]:
        """Get all secrets in the model.

        Args:
            owner: The owner of the secrets to retrieve.

        Returns:
            A list of all secrets in the model.
        """
        args = ['secrets']
        if owner is not None:
            args.extend(['--owner', owner])
        stdout = self.cli(*args, '--format', 'json')
        output = json.loads(stdout)
        return [
            Secret._from_dict({'uri': uri_from_juju, **obj})
            for uri_from_juju, obj in output.items()
        ]

    def show_model(self, model: str | None = None) -> ModelInfo:
        """Get information about the current model (or another model).

        Args:
            model: Name of the model. Accepts the full ``[<controller>:][<user>/]<model>`` form,
                for example ``alice/my-model`` or ``mycontroller:alice/my-model``. If omitted,
                return details about the current model.
        """
        args = ['show-model', '--format', 'json']
        if model is not None:
            args.append(model)
        elif self.model is not None:
            # Use this instance's model if set.
            args.append(self.model)
        stdout = self.cli(*args, include_model=False)
        results = json.loads(stdout)
        info_dict = next(iter(results.values()))
        return ModelInfo._from_dict(info_dict)

    @overload
    def show_secret(
        self,
        identifier: str | SecretURI,
        *,
        reveal: Literal[True],
        revision: int | None = None,
        revisions: Literal[False] = False,
    ) -> RevealedSecret: ...

    @overload
    def show_secret(
        self,
        identifier: str | SecretURI,
        *,
        reveal: Literal[False] = False,
        revision: int | None = None,
        revisions: Literal[False] = False,
    ) -> Secret: ...

    @overload
    def show_secret(
        self,
        identifier: str | SecretURI,
        *,
        reveal: Literal[False] = False,
        revision: None = None,
        revisions: Literal[True],
    ) -> Secret: ...

    def show_secret(
        self,
        identifier: str | SecretURI,
        *,
        reveal: bool = False,
        revision: int | None = None,
        revisions: bool = False,
    ) -> Secret | RevealedSecret:
        """Get the content of a secret.

        Secret labels are not unique: for example, each unit of an application can own a
        secret with the same label. Older versions of Juju return all matching secrets
        when *identifier* is a label, in which case this method returns the first one.
        Current versions of Juju raise an error if a label matches more than one secret.
        To get a specific secret reliably, use its URI.

        Args:
            identifier: Name or URI of the secret to return.
            reveal: Whether to reveal the secret content.
            revision: Revision number of the secret to reveal. If not specified,
                the latest revision is revealed.
            revisions: Whether to include all revisions of the secret. Mutually
                exclusive with *reveal* and *revision*.

        Raises:
            ValueError: if Juju reports an error in the output, for example if it
                couldn't get the secret's content when *reveal* is true.
        """
        args = ['show-secret', identifier, '--format', 'json']
        if reveal:
            args.append('--reveal')
        if revisions:
            args.append('--revisions')
        if revision is not None:
            args.extend(['--revision', str(revision)])
        stdout = self.cli(*args)
        output = json.loads(stdout)
        uri_from_juju, obj = next(iter(output.items()))
        secret = {'uri': uri_from_juju, **obj}

        # On an error with a secret, the command succeeds but Juju reports it in "error".
        if error := obj.get('error'):
            raise ValueError(f'error getting secret {identifier!r}: {error}')

        if reveal:
            # Juju still succeeds if it can't decode the content: it reports the error
            # in the output and omits the content's "Data" field.
            content: dict[str, Any] = obj.get('content') or {}
            if 'Data' not in content:
                if 'error' in content:
                    # Juju serialises a decode error as {}, which loses the message.
                    error = content['error'] or "couldn't decode content"
                else:
                    error = 'no content returned'
                raise ValueError(f'error getting secret {identifier!r}: {error}')
            return RevealedSecret._from_dict(secret)

        return Secret._from_dict(secret)

    def show_unit(self, unit: str) -> UnitInfo:
        """Get information about a unit.

        Args:
            unit: Unit name, for example ``mysql/0``.
        """
        stdout = self.cli('show-unit', unit, '--format', 'json')
        results = json.loads(stdout)
        info_dict = next(iter(results.values()))
        return UnitInfo._from_dict(info_dict)

    def ssh(
        self,
        target: str | int,
        command: str,
        *args: str,
        container: str | None = None,
        direct: bool = False,
        host_key_checks: bool = True,
        proxy: bool = False,
        ssh_options: Iterable[str] = (),
        user: str | None = None,
        ssh_key: str | pathlib.Path | None = None,
    ) -> str:
        """Executes a command using SSH on a machine or container and returns its standard output.

        Args:
            target: Where to run the command; this is a unit name such as ``mysql/0`` or a machine
                ID such as ``0``.
            command: Command to run. Because the command is executed using the shell,
                arguments may also be included here as a single string, for example
                ``juju.ssh('mysql/0', 'echo foo', ...)``.
            args: Arguments of the command.
            container: Name of container for Kubernetes charms. Defaults to the charm container.
            direct: Set to true to connect directly to the target rather than through the
                controller's SSH server. Requires the Juju 4.1 CLI or later, where connecting
                through the controller is the default.
            host_key_checks: Set to false to disable host key checking (insecure).
            proxy: Set to true to proxy the connection through the controller machine's
                OpenSSH server. With Juju 4.1 or later, this only applies if *direct* is true.
            ssh_options: OpenSSH client options, for example ``['-i', '/path/to/private.key']``.
                From Juju 4.1, ``-i`` doesn't apply to the connection to the controller.
                Use *ssh_key* for that.
            user: User account to make connection with. Defaults to ``ubuntu`` account.
                With the Juju 4.1 CLI or later, connecting to a machine as a different user
                requires *direct*.
            ssh_key: Path to an SSH private key to authenticate with the controller's SSH server.
                The matching public key must be added to the model first, using
                :meth:`add_ssh_key`. Requires Juju 4.1 or later.
        """
        # Need this check because str is also an iterable of str.
        if isinstance(ssh_options, str):
            raise TypeError('ssh_options must be an iterable of str, not str')

        cli_args = ['ssh']
        if container is not None:
            cli_args.extend(['--container', container])
        if direct:
            cli_args.append('--direct')
        if not host_key_checks:
            cli_args.append('--no-host-key-checks')
        if proxy:
            cli_args.append('--proxy')
        if ssh_key is not None:
            cli_args.extend(['--ssh-key', str(ssh_key)])
        if user is not None:
            cli_args.append(f'{user}@{target}')
        else:
            cli_args.append(str(target))
        cli_args.extend(ssh_options)
        cli_args.append(command)
        cli_args.extend(args)

        return self.cli(*cli_args)

    def status(self) -> Status:
        """Fetch the status of the current model, including its applications and units."""
        stdout = self.cli('status', '--format', 'json')
        result = json.loads(stdout)
        return Status._from_dict(result)

    def trust(
        self, app: str, *, remove: bool = False, scope: Literal['cluster'] | None = None
    ) -> None:
        """Set the trust status of a deployed application.

        Args:
            app: Application name to set trust status for.
            remove: Set to true to remove trust status.
            scope: On Kubernetes models, this must be set to "cluster", as the trust operation
                grants the charm full access to the cluster.
        """
        args = ['trust', app]
        if remove:
            args.append('--remove')
        if scope is not None:
            args.extend(['--scope', scope])

        self.cli(*args)

    @overload
    def update_cloud(
        self,
        cloud: str,
        definition: str | pathlib.Path | Mapping[str, Any],
        *,
        client: Literal[True],
        controller: str | None = None,
    ) -> None: ...

    @overload
    def update_cloud(
        self,
        cloud: str,
        definition: str | pathlib.Path | Mapping[str, Any],
        *,
        client: bool = False,
        controller: str,
    ) -> None: ...

    def update_cloud(
        self,
        cloud: str,
        definition: str | pathlib.Path | Mapping[str, Any],
        *,
        client: bool = False,
        controller: str | None = None,
    ) -> None:
        """Update cloud information on this client or on a controller (or both).

        Args:
            cloud: Name of the cloud to update.
            definition: A YAML file or a mapping containing the cloud definition.
            client: If true, update the cloud definition on this client. You must specify
                ``client=True`` or provide *controller* (or both).
            controller: If specified, update the cloud definition on the named controller.
        """
        if not client and controller is None:
            raise TypeError('"client" must be true or "controller" must be specified (or both)')

        args = ['update-cloud', cloud]

        if client:
            args.append('--client')
        if controller is not None:
            args.extend(['--controller', controller])

        if isinstance(definition, (str, pathlib.Path)):
            # Use -f instead of --file; juju update-cloud only supports the short form.
            # See: https://github.com/juju/juju/blob/main/cmd/juju/cloud/updatecloud.go
            with self._path_for_juju(definition) as definition_path:
                args.extend(['-f', definition_path])
                self.cli(*args, include_model=False)
        else:
            with tempfile.NamedTemporaryFile('w+', dir=self._temp_dir) as temp_file:
                _yaml.safe_dump(definition, temp_file)
                temp_file.flush()
                args.extend(['-f', temp_file.name])
                self.cli(*args, include_model=False)

    def update_secret(
        self,
        identifier: str | SecretURI,
        content: Mapping[str, str],
        *,
        info: str | None = None,
        name: str | None = None,
        auto_prune: bool = False,
    ) -> None:
        """Update the content of a secret.

        Args:
            identifier: The name or URI of the secret to update.
            content: Key-value pairs that represent the secret content, for example
                ``{'password': 'hunter2'}``.
            info: New description for the secret.
            name: New name for the secret.
            auto_prune: automatically remove revisions that are no longer tracked by any observers.
        """
        args = ['update-secret', identifier]
        if info is not None:
            args.extend(['--info', info])
        if name is not None:
            args.extend(['--name', name])
        if auto_prune:
            args.append('--auto-prune')

        with tempfile.NamedTemporaryFile('w+', dir=self._temp_dir) as file:
            _yaml.safe_dump(content, file)
            file.flush()
            args.extend(['--file', file.name])
            self.cli(*args)

    def version(self) -> Version:
        """Return the parsed Juju CLI version."""
        stdout = self.cli('version', '--format', 'json', '--all', include_model=False)
        version_dict = json.loads(stdout)
        return Version._from_dict(version_dict)

    def wait(
        self,
        ready: Callable[[Status], bool],
        *,
        error: Callable[[Status], bool] | None = None,
        delay: float = 1.0,
        timeout: float | None = None,
        successes: int = 3,
    ) -> Status:
        """Wait until ``ready(status)`` returns ``True``.

        This fetches the Juju status repeatedly (waiting *delay* seconds between each call),
        and returns the last status after the *ready* callable returns ``True`` for *successes*
        times in a row.

        Example::

            juju = jubilant.Juju()
            juju.deploy('snappass-test')
            juju.wait(jubilant.all_active)

            # Or something more complex: wait specifically for 'snappass-test' to be active,
            # and raise if any app or unit is seen in "error" status while waiting.
            juju.wait(
                lambda status: jubilant.all_active(status, 'snappass-test'),
                error=jubilant.any_error,
            )

        For more examples, see `How to use a custom wait condition <https://canonical.com/juju/docs/jubilant/how-to/use-a-custom-wait-condition>`_.

        This function logs the status object after the first status call, and after subsequent
        calls if the status object has changed. Logs are sent to the logger named
        ``jubilant.wait`` at INFO level, so to disable these logs, set the level to WARNING or
        above::

            logging.getLogger('jubilant.wait').setLevel('WARNING')

        How long the wait took is logged to the ``jubilant`` logger at INFO level when the wait
        succeeds, so it is still logged with the status logs disabled. If the wait fails, the
        :class:`WaitError` message includes how long it took.

        Args:
            ready: Callable that takes a :class:`Status` object and returns ``True`` when the wait
                should be considered ready. It needs to return ``True`` *successes* times in a row
                before ``wait`` returns.
            error: Callable that takes a :class:`Status` object and returns ``True`` when ``wait``
                should raise an error (:class:`WaitError`).
            delay: Delay in seconds between status calls.
            timeout: Overall timeout in seconds; :class:`TimeoutError` is raised if this
                is reached, including when a status call is still running at the deadline.
                If not specified, uses the *wait_timeout* specified when the instance was
                created.
            successes: Number of times *ready* must return ``True`` for the wait to succeed.

        Raises:
            TimeoutError: If the *timeout* is reached. The exception message includes how long
                the wait took, and a string representation of the last status, if any.
            WaitError: If the *error* callable returns ``True``. The exception message includes
                how long the wait took and a string representation of the last status.
        """
        if timeout is None:
            timeout = self.wait_timeout

        status = None
        success_count = 0
        start = time.monotonic()

        while time.monotonic() - start < timeout:
            prev_status = status

            # Bound the status call by the time left, so that a hung "juju status" (for
            # example, when the controller is unreachable) can't overrun the overall timeout.
            remaining = timeout - (time.monotonic() - start)
            try:
                stdout, _ = self._cli('status', '--format', 'json', log=False, timeout=remaining)
            except subprocess.TimeoutExpired:
                break
            result = json.loads(stdout)
            status = Status._from_dict(result)

            if status != prev_status:
                # Emit app status diff lines. For each app, also emit unit status diff lines.
                # Sort according to app/unit names to keep the output consistent.
                prev_apps = prev_status.apps if prev_status else {}
                for app_name, new_app in sorted(status.apps.items()):
                    prev_app = prev_apps.get(app_name)
                    prev_app_status = prev_app.app_status if prev_app else None
                    items = [(app_name, prev_app_status, new_app.app_status)]

                    prev_units = prev_app.units if prev_app else {}
                    for unit_name, new_unit in sorted(new_app.units.items()):
                        prev_unit = prev_units.get(unit_name)
                        prev_unit_status = prev_unit.workload_status if prev_unit else None
                        items.append((unit_name, prev_unit_status, new_unit.workload_status))

                    for name, prev, new in items:
                        _log_short_status_if_needed(name, prev, new)

                # The verbose gron diff lines are always logged at DEBUG level.
                diff = _status_diff(prev_status, status)
                if diff:
                    logger_wait.debug('wait: status changed:\n%s', diff)

            if error is not None and error(status):
                name = getattr(error, '__qualname__', repr(error))
                elapsed = time.monotonic() - start
                message = f'error function {name} returned true after {elapsed:.1f}s'
                raise WaitError(_wait_failure_message(message, status))

            if ready(status):
                success_count += 1
                if success_count >= successes:
                    elapsed = time.monotonic() - start
                    logger.info('wait: ready after %.1fs', elapsed)
                    return status
            else:
                success_count = 0

            time.sleep(delay)

        if status is None:
            raise TimeoutError(f'wait timed out after {timeout}s')
        raise TimeoutError(_wait_failure_message(f'wait timed out after {timeout}s', status))

    @functools.cached_property
    def _juju_is_snap(self) -> bool:
        which = shutil.which(self.cli_binary)
        return which is not None and '/snap/' in which

    @functools.cached_property
    def _snap_name(self) -> str:
        """Snap instance name, such as ``juju``, or ``juju_3`` for a parallel install."""
        which = shutil.which(self.cli_binary)
        assert which is not None
        # Commands in /snap/bin are named "<instance>" or "<instance>.<app>". An alias
        # is a relative symlink to one of those, so follow it to get the instance name.
        if os.path.islink(which) and '/' not in (target := os.readlink(which)):
            which = target
        return os.path.basename(which).split('.')[0]

    @functools.cached_property
    def _temp_dir(self) -> str:
        if self._juju_is_snap:
            # If Juju is running as a snap, we can't use /tmp, so put temp files in the
            # snap's own directory instead.
            temp_dir = os.path.expanduser(f'~/snap/{self._snap_name}/common')
            os.makedirs(temp_dir, exist_ok=True)
            return temp_dir
        else:
            return tempfile.gettempdir()

    @contextlib.contextmanager
    def _path_for_juju(self, path: str | pathlib.Path) -> Generator[str]:
        """Yield a path Juju can access, copying into a snap-safe temp dir if needed."""
        path = str(path)
        if not self._juju_is_snap:
            yield path
            return

        with tempfile.TemporaryDirectory(dir=self._temp_dir) as temp_dir:
            temp = os.path.join(temp_dir, os.path.basename(path))
            shutil.copy(path, temp)
            yield temp

    # This context manager is for deploy() and refresh(), and automatically copies
    # a local charm file and local resource files into a temporary directory if Juju
    # is running as a snap (in which case /tmp is not accessible).
    @contextlib.contextmanager
    def _deploy_tempdir(
        self,
        charm: str | pathlib.Path | None,
        resources: Mapping[str, str] | None,
    ) -> Generator[tuple[str | None, Mapping[str, str] | None]]:
        if isinstance(charm, pathlib.Path):
            # We add "./" to any relative pathlib.Path objects in their string form.
            # pathlib.Path removes the redundant "./", which we need to prevent Juju
            # from saying the path is ambiguous.
            charm = str(charm) if charm.is_absolute() else f'./{charm}'
        charm_needs_temp = charm is not None and charm.startswith(('.', '/'))
        resources_needs_temp = resources is not None and any(
            v.startswith(('.', '/')) for v in resources.values()
        )
        needs_temp = self._juju_is_snap and (charm_needs_temp or resources_needs_temp)
        if not needs_temp:
            yield charm, resources
            return

        with tempfile.TemporaryDirectory(dir=self._temp_dir) as td:
            temp_dir = pathlib.Path(td)
            if charm_needs_temp:
                assert charm is not None
                temp = temp_dir / '_temp.charm'
                shutil.copy(charm, temp)
                charm = str(temp)

            if resources_needs_temp:
                assert resources is not None
                resources = dict(resources)
                for k, v in resources.items():
                    if v.startswith(('.', '/')):
                        ext = pathlib.PurePath(v).suffix
                        resources[k] = str(temp_dir / (k + ext))
                        shutil.copy(v, resources[k])

            yield charm, resources


def _format_config(k: str, v: ConfigValue) -> str:
    if isinstance(v, bool):
        v = 'true' if v else 'false'
    return f'{k}={v}'


def _parse_model_ref(s: str) -> tuple[str | None, str | None, str]:
    controller: str | None = None
    user: str | None = None
    if ':' in s:
        controller, s = s.split(':', 1)
    if '/' in s:
        user, s = s.split('/', 1)
    return controller, user, s


def _same_model(a: str | None, b: str | None) -> bool:
    """Whether two ``[<controller>:][<user>/]<model>`` references identify the same model.

    An unset controller or user on either side is treated as "the default" and
    matches a set value on the other side; a set value on both sides must match.
    """
    if a is None or b is None:
        return a is b
    if a == b:
        return True
    ca, ua, ma = _parse_model_ref(a)
    cb, ub, mb = _parse_model_ref(b)
    if ma != mb:
        return False
    if ca and cb and ca != cb:
        return False
    if ua and ub and ua != ub:
        return False
    return True


def _log_short_status_if_needed(name: str, old: StatusInfo | None, new: StatusInfo) -> None:
    level = logging.ERROR if new.current == 'error' else logging.INFO
    if old is None:
        logger_wait.log(level, '[%s] status: %s (%s)', name, new.current, new.message)
        return
    if (old.current, old.message) == (new.current, new.message):
        return
    template = '[%s] status changed: %s (%s) -> %s (%s)'
    logger_wait.log(level, template, name, old.current, old.message, new.current, new.message)


def _wait_failure_message(message: str, status: Status) -> str:
    """Return a failure message with a short summary and the string representation of `status`."""
    items: list[tuple[str, str, str]] = []
    for app_name, app in sorted(status.apps.items()):
        items.append((app_name, app.app_status.current, app.app_status.message))

        for unit_name, unit in sorted(app.units.items()):
            items.append((unit_name, unit.workload_status.current, unit.workload_status.message))

    if items:
        message += '\n' + '\n'.join(
            f'[{name}] status: {current} ({status_message})'
            for name, current, status_message in items
        )

    return f'{message}\n::group::Full Status\n{status}\n::endgroup::'


def _status_diff(old: Status | None, new: Status) -> str:
    """Return a line-based diff of two status objects."""
    if old is None:
        old_lines = []
    else:
        old_lines = [line for line in _pretty.gron(old) if _status_line_ok(line)]
    new_lines = [line for line in _pretty.gron(new) if _status_line_ok(line)]
    return '\n'.join(_pretty.diff(old_lines, new_lines))


def _status_line_ok(line: str) -> bool:
    """Return whether the status line should be included in the diff."""
    # Exclude controller timestamp as it changes every update and is just noise.
    field, _, _ = line.partition(' = ')
    if field == '.controller.timestamp':
        return False
    # Exclude status-updated-since timestamps as they just add noise (and log lines already
    # include timestamps).
    if field.endswith('.since'):
        return False
    return True
