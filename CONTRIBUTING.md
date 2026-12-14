# Contributing and developing

Anyone can contribute to Jubilant. It's best to start by [opening an issue](https://github.com/canonical/jubilant/issues) with a clear description of the problem or feature request, but you can also [open a pull request](https://github.com/canonical/jubilant/pulls) directly.

Jubilant uses [`uv`](https://docs.astral.sh/uv/) to manage Python dependencies and tools, so you'll need to [install uv](https://docs.astral.sh/uv/#installation) to work on the library. You'll also need `make` to run local development tasks (but you probably have `make` installed already).

After that, clone the Jubilant codebase and use `make all` to run various checks and the unit tests:

```
$ git clone https://github.com/canonical/jubilant  # Or your fork
Cloning into 'jubilant'...
...
$ cd jubilant
$ make all
...
========== 107 passed in 0.26s ==========
```

To contribute a code change, write your fix or feature, add tests and docs, then run `make all` before you push and create a PR. Once you create a PR, GitHub will also run the integration tests, which takes several minutes.


## Developing in a workshop

If you'd rather not install the tools on your host, the `dev` [Workshop](https://ubuntu.com/workshop) in `.workshop/` is a container with `uv`, `make`, Jubilant's development dependencies, and the [Pi](https://pi.dev) coding agent:

```
$ sudo snap install workshop --classic
$ workshop launch dev
$ workshop run dev all
```

The `all`, `format`, `lint`, and `unit` actions run the `make` targets with the same names. Extra arguments to `unit` are passed to `pytest`, so `workshop run dev unit -k test_defaults` is the same as `make unit ARGS='-k test_defaults'`. An argument containing whitespace won't survive: the `make` recipe expands `$(ARGS)` unquoted, so `-k 'test_a and not test_b'` reaches `pytest` as four arguments whether you go through the workshop or run `make` yourself. The workshop keeps its virtual environment outside the project directory, so it doesn't share or overwrite the `.venv` on your host.

The `pi` action runs Pi in the workshop, with access to the project directory but not the rest of your host. Pi's settings and credentials are kept in a mount, so they survive `workshop refresh`.

The `dev` workshop has no integration test actions, because the integration tests need Juju controllers, which a container can't run. The `integration` workshop is a virtual machine with an LXD controller and a Kubernetes controller on Juju 4.0, set up the same way as in CI. CI also tests Juju 3.6; to try it here, change the channel in `.workshop/juju/concierge.yaml` and refresh the workshop, which bootstraps the controllers again.

Before the first launch, check that Workshop's LXD storage pool has room: `lxc storage info workshop` shows its total and used space. The pool starts at about 29GiB, and this workshop can use up to 30GiB, so you may need to grow it with `lxc storage set workshop size=64GiB`. A pool can't be shrunk again.

```
$ workshop launch integration
$ workshop run integration pack
$ workshop run integration integration-k8s
$ workshop run integration integration-machine
```

Extra arguments to `integration-k8s` and `integration-machine` are passed to `pytest`, as for `unit`. Each action points its tests at the controller they need, without changing the current controller.

The `integration` workshop is much heavier than `dev`. Its first launch takes around 20 minutes, mostly to bootstrap the controllers, and it uses 4 CPUs, 12GiB of memory, and a 30GiB disk. A `workshop refresh` rebuilds the machine and bootstraps the controllers again. Before you refresh or remove the workshop, stop Kubernetes with `workshop exec integration -- sudo snap stop k8s`, otherwise Workshop can time out waiting for the machine to shut down.


## Pull requests

Changes are proposed as [pull requests on GitHub](https://github.com/canonical/jubilant/pulls).

Pull requests should have a short title that follows the [conventional commit style](https://www.conventionalcommits.org/en/) using one of these types:

- chore
- ci
- docs
- feat
- fix
- perf
- refactor
- revert
- test

Some examples:

- feat: add support for a new `juju status` field
- fix!: correct the handling of apps with no units in `Juju.wait`
- docs: clarify how to run the integration tests

We consider Jubilant too small a project to use scopes, so we don't use them.

Note that the commit messages to the PR's branch do not need to follow the conventional commit format, as these will be squashed into a single commit to `main` using the PR title as the commit message.

To help us review your changes, please rebase your pull request onto the `main` branch before you request a review. If you need to bring in the latest changes from `main` after the review has started, please use a merge commit.


## Documentation

The published docs at [canonical.com/juju/docs/jubilant](https://canonical.com/juju/docs/jubilant/) are automatically built from the top-level `docs` directory.

The docs are based on Canonical's [Sphinx Stack](https://github.com/canonical/sphinx-stack). To upgrade Sphinx Stack, see [Update the new Sphinx Stack](https://documentation.ubuntu.com/sphinx-stack/latest/how-to/update-sphinx-stack/new-sphinx-stack/). The Jubilant maintainers handle this.

Sphinx Stack provides [`docs/conf.py`](./docs/conf.py), which we've customised with project metadata (as expected). We've also added config that goes beyond the provisions of Sphinx Stack. Search for `[BEYOND SPHINX STACK]` in `docs/conf.py`.

### Contributing docs

We use [MyST Markdown](https://mystmd.org/) for most pages and arrange the pages according to [Diátaxis](https://diataxis.fr/). Make sure to follow the [Charm Tech documentation style guide](https://github.com/canonical/charm-tech/blob/main/style/docs.md).

To contribute, first fork this repo, then edit the relevant source files:

- Tutorial - [`/docs/tutorial/getting-started.md`](./docs/tutorial/getting-started.md)
- How-to guides - [`/docs/how-to`](./docs/how-to)
- Reference - Automatically generated from Python docstrings
- Explanation - [`/docs/explanation`](./docs/explanation)

Next, build the documentation locally to check that everything looks right:

- `make -C docs run` - Build the docs and serve them locally. The docs automatically rebuild whenever you edit a file.
- `make -C docs spelling` - Check spelling in the doc source files.
- `make -C docs help` - List all doc commands.

Finally, [propose your changes using a pull request](#pull-requests). When you create the pull request, our documentation host (Read the Docs) automatically builds a preview of the docs. To open the preview, look for a PR check called `docs/readthedocs.com:canonical-juju-jubilant`, which links to the preview.


## Doing a release

To create a new release of Jubilant:

1. Draft a release:
   1. [Draft a new release](https://github.com/canonical/jubilant/releases/new) on GitHub. The tag should start with a `v`, like `v1.2.3`.
   2. In the release notes, drop the `by @author` credit for anyone in the Charm Tech team (including Copilot and other AI users), and drop dependabot PRs entirely.
   3. Sort the PRs by type: breaking changes first, then feat, fix, docs, chore, ci.
   4. Add a short summary after the version in the release title, like `v1.2.3: Add foo command, fix bar`.
2. Create a pre-release PR:
   1. Update the `__version__` field in [`jubilant/__init__.py`](https://github.com/canonical/jubilant/blob/main/jubilant/__init__.py) to the new version.
   2. Add a changelog entry to [`CHANGES.md`](https://github.com/canonical/jubilant/blob/main/CHANGES.md) for the new version.
   3. Put the release summary and notes in the PR description for review. Put the notes in a code block to avoid @-ing people.
   4. Get the PR reviewed and merged.
3. Publish the release:
   1. Publish the draft release on GitHub. This triggers the [`publish.yaml` workflow](https://github.com/canonical/jubilant/blob/main/.github/workflows/publish.yaml), which automatically publishes the package to PyPI and runs the SBOM and security scan workflow.
   2. On the summary page of the workflow run, locate the `secscan-report-upload` artifact. Download it and upload it to the [SSDLC Jubilant folder in Drive](https://drive.google.com/drive/folders/1bLJL4wJwicxaGY2hc5Xz4vSjENUt5Zjw?usp=share_link). Open the report and verify that the security scan has not found any vulnerabilities.
   3. Check that the new version appears in the [PyPI version history](https://pypi.org/project/jubilant/#history).
