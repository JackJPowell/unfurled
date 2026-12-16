"""Backup job HTTP contracts and System operations."""

from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aioresponses import aioresponses

from unfurled import Remote
from unfurled.api import CoreAPI
from unfurled.helpers.exceptions import HTTPError

from .conftest import BASE_URL
from .test_api import core_test_server

JOB = {
    "job_id": "backup-1",
    "type": "EXPORT",
    "state": "RUNNING",
    "progress": {"phase": "PREPARE", "current_step": 1, "total_steps": 14},
    "created_at": "2026-12-16T10:00:00Z",
}


@pytest.mark.parametrize("jobs", [[], [JOB]])
async def test_list_jobs_preserves_raw_records(remote: Remote, jobs: list[dict]):
    with aioresponses() as responses:
        responses.get(f"{BASE_URL}system/backup/jobs", payload=jobs)
        assert await remote.system.get_backup_jobs() == jobs


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_job_id_is_one_path_segment(method: str):
    job_id = "backup/../job ?query=1#tag%é"

    async def job_handler(request: web.Request) -> web.Response:
        assert request.match_info["job_id"] == job_id
        assert not request.query
        return web.json_response(JOB)

    app = web.Application()
    app.router.add_route(method, "/api/system/backup/jobs/{job_id}", job_handler)
    async with core_test_server(app) as base, CoreAPI(base) as api:
        operation = api.get_backup_job if method == "GET" else api.delete_backup_job
        assert await operation(job_id) == JOB


@pytest.mark.parametrize("body", [None, {}, {"custom_integrations": True}])
async def test_export_options_and_accepted_job(body: dict | None):
    async with CoreAPI(BASE_URL) as api:
        with aioresponses() as responses:
            responses.post(f"{BASE_URL}system/backup/export", status=202, payload=JOB)
            assert await api.post_backup_export(body) == JOB
            request = next(iter(responses.requests.values()))[0]
            assert request.kwargs["json"] == body


@pytest.mark.parametrize(
    ("operation", "args", "path", "method", "status"),
    [
        ("get_backup_jobs", (), "jobs", "GET", 403),
        ("get_backup_jobs", (), "jobs", "GET", 404),
        ("get_backup_job", ("backup-1",), "jobs/backup-1", "GET", 404),
        ("delete_backup_job", ("backup-1",), "jobs/backup-1", "DELETE", 409),
        ("start_backup_export", (), "export", "POST", 409),
        ("start_backup_export", (), "export", "POST", 507),
    ],
)
async def test_errors_propagate_without_retry(
    remote: Remote, operation: str, args: tuple, path: str, method: str, status: int
):
    with aioresponses() as responses:
        responses.add(
            f"{BASE_URL}system/backup/{path}",
            method=method,
            status=status,
            payload={"code": "BACKUP_ERROR", "message": "Backup unavailable"},
        )
        with pytest.raises(HTTPError) as error:
            await getattr(remote.system, operation)(*args)
        assert error.value.status_code == status
        assert "Backup unavailable" in error.value.message
        assert len(responses.requests) == 1


@pytest.mark.parametrize("custom_integrations", [False, True])
async def test_system_export_options(remote: Remote, custom_integrations: bool):
    remote._ensure_awake = AsyncMock()
    remote.api.post_backup_export = AsyncMock(return_value=JOB)

    if custom_integrations:
        result = await remote.system.start_backup_export(custom_integrations=True)
    else:
        result = await remote.system.start_backup_export()

    assert result is JOB
    remote._ensure_awake.assert_awaited_once_with()
    remote.api.post_backup_export.assert_awaited_once_with(
        {"custom_integrations": custom_integrations}
    )


@pytest.mark.parametrize("operation", ["get_backup_job", "delete_backup_job"])
async def test_system_job_operation_preserves_response(remote: Remote, operation: str):
    remote._ensure_awake = AsyncMock()
    api_operation = AsyncMock(return_value=JOB)
    setattr(remote.api, operation, api_operation)

    assert await getattr(remote.system, operation)("backup-1") is JOB
    remote._ensure_awake.assert_awaited_once_with()
    api_operation.assert_awaited_once_with("backup-1")
