"""
Run pytest to test v6-diagnostics locally.

    uv sync --group dev
    uv run pytest test/test.py -v
"""

import errno
import importlib

import pandas as pd
from requests.exceptions import ConnectionError

from vantage6.algorithm.mock.network import MockNetwork

bf = importlib.import_module("v6_diagnostics.base_features")

DATABASE_LABEL = "Database"


def test_diagnose_local_proxy_subtask_stop():
    """Federated subtask should return True."""
    network = MockNetwork(
        datasets=[{DATABASE_LABEL: {"database": pd.DataFrame({"a": [1]})}}],
        module_name="v6_diagnostics",
    )
    client = network.user_client
    org_ids = [org["id"] for org in client.organization.list()]

    task = client.task.create(
        method="diagnose_local_proxy_subtask_stop",
        arguments={},
        organizations=[org_ids[0]],
    )
    results = client.wait_for_results(task.get("id"))
    assert results[0] is True


def test_diagnose_environment():
    result = bf.diagnose_environment()
    assert result.success is True
    assert result.name == "ENVIRONMENT"


def test_diagnose_input_file(tmp_path, monkeypatch):
    input_file = tmp_path / "input.json"
    input_file.write_bytes(b'{"test": true}')
    monkeypatch.setenv("INPUT_FILE", str(input_file))

    result = bf.diagnose_input_file()
    assert result.success is True


def test_diagnose_output_file(tmp_path, monkeypatch):
    output_file = tmp_path / "output.json"
    monkeypatch.setenv("OUTPUT_FILE", str(output_file))

    result = bf.diagnose_output_file()
    assert result.success is True
    assert output_file.read_text() == "test"


def test_diagnose_token(monkeypatch):
    monkeypatch.setenv("CONTAINER_TOKEN", "test-token")

    result = bf.diagnose_token()
    assert result.success is True
    assert result.payload == "test-token"


def test_diagnose_local_proxy(monkeypatch):
    monkeypatch.setenv("HOST", "http://localhost")
    monkeypatch.setenv("PORT", "5000")
    monkeypatch.setenv("CONTAINER_TOKEN", "test-token")

    class MockResponse:
        status_code = 200

    calls = []

    def mock_get(*args, **kwargs):
        calls.append((args, kwargs))
        return MockResponse()

    monkeypatch.setattr(bf.requests, "get", mock_get)

    result = bf.diagnose_local_proxy()
    assert result.success is True
    # HQ requires authentication for /version since 5.2
    assert calls[0][1]["headers"] == {"Authorization": "Bearer test-token"}


def test_diagnose_isolation_blocks_connection(monkeypatch):
    def raise_connection_error(*_args, **_kwargs):
        raise ConnectionError("blocked")

    monkeypatch.setattr(bf.requests, "get", raise_connection_error)

    result = bf.diagnose_isolation()
    assert result.success is True


def test_diagnose_isolation_fails_when_reachable(monkeypatch):
    class MockResponse:
        status_code = 200

    monkeypatch.setattr(
        bf.requests,
        "get",
        lambda *_args, **_kwargs: MockResponse(),
    )

    result = bf.diagnose_isolation()
    assert result.success is False


def test_diagnose_session_folder_writable_on_old_node(tmp_path, monkeypatch):
    """Nodes < 5.2 have no shared folder and mount the session folder writable"""
    monkeypatch.setenv("SESSION_FOLDER", str(tmp_path))
    monkeypatch.delenv(bf.SESSION_SHARED_FOLDER_ENV, raising=False)

    result = bf.diagnose_session_folder()
    assert result.success is True
    assert (tmp_path / "v6_diagnostics_test.txt").exists()


def _setup_5_2_node(tmp_path, monkeypatch):
    session = tmp_path / "session"
    shared = tmp_path / "shared"
    session.mkdir()
    monkeypatch.setenv("SESSION_FOLDER", str(session))
    monkeypatch.setenv(bf.SESSION_SHARED_FOLDER_ENV, str(shared))
    return session, shared


def test_diagnose_session_folder_read_only(tmp_path, monkeypatch):
    _setup_5_2_node(tmp_path, monkeypatch)

    def raise_read_only(*_args, **_kwargs):
        raise OSError(errno.EROFS, "Read-only file system")

    monkeypatch.setattr(bf.Path, "write_text", raise_read_only)

    result = bf.diagnose_session_folder()
    assert result.success is True


def test_diagnose_session_folder_fails_when_writable(tmp_path, monkeypatch):
    """On 5.2+ nodes, an algorithm must not be able to write the session folder"""
    _setup_5_2_node(tmp_path, monkeypatch)

    result = bf.diagnose_session_folder()
    assert result.success is False


def test_diagnose_session_shared_folder(tmp_path, monkeypatch):
    session, shared = _setup_5_2_node(tmp_path, monkeypatch)

    result = bf.diagnose_session_shared_folder()
    assert result.success is True
    assert (shared / "v6_diagnostics_test.txt").exists()
    assert not (session / "v6_diagnostics_test.txt").exists()


def test_diagnose_session_shared_folder_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_FOLDER", str(tmp_path))
    monkeypatch.delenv(bf.SESSION_SHARED_FOLDER_ENV, raising=False)

    result = bf.diagnose_session_shared_folder()
    assert result.success is True
    assert (tmp_path / "v6_diagnostics_test.txt").exists()


def test_diagnose_dataframe_readable(tmp_path, monkeypatch):
    """Session dataframe probe should read parquet files from the session folder."""
    df = pd.DataFrame({"a": [1, 2]})
    df.to_parquet(tmp_path / "test-df.parquet")
    monkeypatch.setenv("SESSION_FOLDER", str(tmp_path))
    monkeypatch.setenv("USER_REQUESTED_DATAFRAMES", "test-df")

    result = bf.diagnose_dataframe_readable()
    assert result.success is True
    assert result.payload == [{"label": "test-df", "shape": (2, 1)}]


def test_base_features():
    """Central diagnostics should complete when a session dataframe is available."""
    network = MockNetwork(
        datasets=[{DATABASE_LABEL: {"database": pd.DataFrame({"a": [1]})}}],
        module_name="v6_diagnostics",
    )
    client = network.user_client
    org_ids = [org["id"] for org in client.organization.list()]
    databases = [{"type": "dataframe", "dataframe_id": network.hq.dataframes[0]["id"]}]

    task = client.task.create(
        method="base_features",
        arguments={},
        organizations=[org_ids[0]],
        databases=databases,
    )
    results = client.wait_for_results(task.get("id"))
    assert results
    diagnostics = results[0]
    assert len(diagnostics) == 11
    assert {diag["name"] for diag in diagnostics} == {
        "SESSION_SHARED_FOLDER",
        "ENVIRONMENT",
        "INPUT_FILE",
        "OUTPUT_FILE",
        "CONTAINER_TOKEN",
        "LOCAL_PROXY",
        "CREATE_SUBTASK",
        "ISOLATION",
        "SESSION_FOLDER",
        "DATAFRAME_READABLE",
        "DATAFRAME ENV VARS",
    }


def test_diagnose_database(monkeypatch):
    monkeypatch.setenv(
        "USER_REQUESTED_DATAFRAMES",
        '[{"type": "dataframe", "dataframe_id": 1}]',
    )

    result = bf.diagnose_database()
    assert result.success is True
