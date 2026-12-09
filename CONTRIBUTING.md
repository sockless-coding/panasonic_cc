# Contribution guidelines

Contributing to this project should be as easy and transparent as possible, whether it's:

- Reporting a bug
- Discussing the current state of the code
- Submitting a fix
- Proposing new features

## Github is used for everything

Github is used to host code, to track issues and feature requests, as well as accept pull requests.

Pull requests are the best way to propose changes to the codebase.

1. Fork the repo and create your branch from `master`.
2. If you've changed something, update the documentation.
3. Follow the coding style below.
4. Run the unit tests described below.
5. Issue that pull request!

## Any contributions you make will be under the MIT Software License

In short, when you submit code changes, your submissions are understood to be under the same [MIT License](http://choosealicense.com/licenses/mit/) that covers the project. Feel free to contact the maintainers if that's a concern.

## Report bugs using Github's [issues](../../issues)

GitHub issues are used to track public bugs.
Report a bug by [opening a new issue](../../issues/new/choose); it's that easy!

## Write bug reports with detail, background, and sample code

**Great Bug Reports** tend to have:

- A quick summary and/or background
- Steps to reproduce
  - Be specific!
  - Give sample code if you can.
- What you expected would happen
- What actually happens
- Notes (possibly including why you think this might be happening, or stuff you tried that didn't work)

People *love* thorough bug reports. I'm not even kidding.

## Use a Consistent Coding Style

Use [black](https://github.com/ambv/black) to make sure the code follows the style.

## Test your code modification

### Unit tests

The tests use [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component),
which needs Python 3.14 and runs best on Linux, macOS or WSL:

```bash
python3.14 -m venv .venv
source .venv/bin/activate
pip install -r requirements_test.txt
pytest
```

On Windows, or without Python 3.14, run them in Docker instead:

```bash
docker build -f Dockerfile.test -t panasonic-cc-test .
docker run --rm -v "$PWD:/src:ro" panasonic-cc-test
```

Extra arguments are passed to pytest, e.g. `docker run --rm -v "$PWD:/src:ro" panasonic-cc-test -k reconfigure`.
In PowerShell use `${PWD}` instead of `$PWD`.

The same tests run on every push and pull request in GitHub Actions.

### Running Home Assistant

To try changes in a test Home Assistant instance, copy the checkout’s
[`custom_components/panasonic_cc`](custom_components/panasonic_cc) directory to
`<config>/custom_components/panasonic_cc` in that instance, then restart it.
Follow the [setup instructions](README.md#set-up-the-integration) to add the integration.
After editing the checkout, copy the updated files and restart the test instance again.

## License

By contributing, you agree that your contributions will be licensed under its MIT License.
