"""Keep offline tests and their subprocesses out of the desktop user profile."""

from tempfile import TemporaryDirectory

import pytest


# The tech_connector package imports its path constants during collection.
# Set the environment before pytest imports any nested package or conftest.
_profile = TemporaryDirectory(prefix="tech_connector_test_profile_")
_env = pytest.MonkeyPatch()
_env.setenv("AI_STUDIO_APP_DIR", _profile.name)


def pytest_unconfigure(config):
    _env.undo()
    _profile.cleanup()
