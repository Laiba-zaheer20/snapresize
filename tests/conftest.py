"""Shared test setup: loads app/app.py and worker/worker.py with a temporary data folder (no database needed)."""
import importlib.util
import os
import pathlib
import sys
import tempfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Must be set before the modules are imported: they create their folders at import time.
DATA_DIR = tempfile.mkdtemp(prefix="snapresize-test-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["APP_VERSION"] = "v-test"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


app_module = load("snap_app", ROOT / "app" / "app.py")
worker_module = load("snap_worker", ROOT / "worker" / "worker.py")


@pytest.fixture
def app_mod():
    return app_module


@pytest.fixture
def worker_mod():
    return worker_module


@pytest.fixture
def client():
    app_module.app.config["TESTING"] = True
    with app_module.app.test_client() as c:
        yield c


@pytest.fixture(autouse=True)
def empty_cache():
    # Each test starts with an empty Job Cache and zeroed counters
    app_module._job_cache.clear()
    app_module._cache_stats.update(hits=0, misses=0)
    yield
