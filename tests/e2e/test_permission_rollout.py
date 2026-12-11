"""A published permission change takes effect when its snapshot is selected and loaded."""

import pytest
from fastapi.testclient import TestClient
from tests.conftest import ADMIN_HEADERS, SERVICE_TOKEN

from runtime_service.orchestrator import Orchestrator
from runtime_service.snapshot import SnapshotClient, SnapshotStore
from toollayer_mock_llm import MockLLMProvider

pytestmark = pytest.mark.e2e


def test_permission_rollout(
    published_snapshot,
    control_plane,
    runtime_executor,
    snapshot_verification,
    outbound,
):
    from runtime_service.main import create_app

    connector = "/admin/v1/connectors/support-api"
    target = "get_support_ticket"
    grant = {
        "operation_key": "get /v1/tickets/{ticket_id}",
        "access_mode": "restricted",
        "allowed_roles": ["support-lead"],
    }

    def admin(method, path, **kwargs):
        response = control_plane.request(method, path, headers=ADMIN_HEADERS, **kwargs)
        response.raise_for_status()
        return response.json()

    def execute(client, role):
        return client.post(
            f"/v1/tools/{target}/execute",
            headers={"x-toollayer-caller": "reviewer@example.org", "x-toollayer-roles": role},
            json={"arguments": {"ticket_id": "TKT-1001"}},
        )

    store = SnapshotStore(
        SnapshotClient(
            base_url=str(control_plane.base_url),
            client=control_plane,
            service_token=SERVICE_TOKEN,
            verification=snapshot_verification,
        ),
        deployment_key="demo-workspace",
    )
    engine = Orchestrator(store=store, provider=MockLLMProvider(), executor=runtime_executor)
    with TestClient(create_app(engine)) as runtime:
        initial = runtime.post("/v1/snapshot/refresh").json()
        assert initial["snapshot_id"] == published_snapshot["snapshot_id"]
        assert execute(runtime, "support-agent").status_code == 200

        # Publication consumed the draft. A permission patch alone cannot start a review.
        missing = control_plane.patch(
            f"{connector}/draft",
            headers=ADMIN_HEADERS,
            json={"expected_revision": 1, "operations": [grant]},
        )
        assert missing.status_code == 404

        original = admin("GET", f"{connector}/versions/0.1.0")
        draft_url = f"{connector}/versions/0.1.0/draft"
        draft = admin("POST", draft_url)
        assert draft["source"]["digest"] == original["summary"]["document_digest"]
        assert draft["analysis"]["base_version"] == "0.1.0"
        assert control_plane.post(draft_url, headers=ADMIN_HEADERS).status_code == 409
        reviewed = admin(
            "PATCH",
            f"{connector}/draft",
            json={
                "expected_revision": draft["revision"],
                "operations": [grant],
            },
        )
        admin(
            "POST",
            f"{connector}/publish",
            json={
                "expected_revision": reviewed["revision"],
                "version": "0.1.1",
            },
        )
        assert admin("GET", f"{connector}/versions/0.1.0") == original
        old = original["document"]["tools"]
        document = admin("GET", f"{connector}/versions/0.1.1")["document"]
        for field in ("source", "runtime", "labels", "display_name", "summary"):
            assert document[field] == original["document"][field]
        new = document["tools"]
        assert [t["tool_name"] for t in old if t not in new] == [target]
        assert [t["tool_name"] for t in new if t not in old] == [target]
        before = next(t for t in old if t["tool_name"] == target)
        after = next(t for t in new if t["tool_name"] == target)
        expected_policy = {**before["policy"], "access": after["policy"]["access"]}
        assert {**before, "policy": expected_policy} == after
        assert runtime.post("/v1/snapshot/refresh").json() == initial
        assert execute(runtime, "support-agent").status_code == 200

        active = admin(
            "POST",
            "/admin/v1/deployments/demo-workspace/snapshots",
            json={
                "selections": [{"connector_key": "support-api", "version": "0.1.1"}],
            },
        )
        loaded = runtime.post("/v1/snapshot/refresh").json()
        assert loaded["snapshot_revision"] == 2
        assert loaded["snapshot_id"] == active["snapshot_id"] != initial["snapshot_id"]
        sent = len(outbound.sent)
        denied = execute(runtime, "support-agent")
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "role_not_permitted"
        assert len(outbound.sent) == sent
        assert execute(runtime, "support-lead").status_code == 200
