"""Integration tests verifying all 10 PRD demo steps against PostgreSQL.

Requires a running PostgreSQL instance configured via DATABASE_URL (or
TEST_DATABASE_URL to isolate test runs from a development database).
"""

import asyncio
import os
from collections.abc import AsyncGenerator
from contextlib import contextmanager
from typing import Any, Iterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, text

# Point the application at TEST_DATABASE_URL if explicitly provided.
if os.getenv("TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]

from app.database import async_session_factory, dispose_db, engine, init_db
from app.main import app


@contextmanager
def capture_sql_queries() -> Iterator[list[str]]:
    """Record SQL statements executed against the SQLAlchemy async engine."""
    queries: list[str] = []

    def _before_cursor_execute(
        _conn: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        queries.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _before_cursor_execute)
    try:
        yield queries
    finally:
        event.remove(
            engine.sync_engine, "before_cursor_execute", _before_cursor_execute
        )


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    """Provide an HTTPX AsyncClient wired to the FastAPI app with a clean DB."""
    await init_db()
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE TABLE users RESTART IDENTITY CASCADE"))

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    await dispose_db()


async def gql(
    client: AsyncClient,
    query: str,
    variables: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Execute a GraphQL operation against /graphql and return the JSON payload."""
    payload: dict[str, Any] = {"query": query}
    if variables is not None:
        payload["variables"] = variables
    response = await client.post("/graphql", json=payload, headers=headers or {})
    assert response.status_code == 200, response.text
    return response.json()


CREATE_USER_MUTATION = """
mutation CreateUser($input: CreateUserInput!) {
  createUser(input: $input) {
    id
    fullName
    email
    role
    department
    bio
    avatarUrl
    isActive
    managerId
    createdAt
    updatedAt
  }
}
"""


async def seed_org_chart(client: AsyncClient) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Demo Step 1 helper: create 1 manager and 3 direct reports."""
    mgr_res = await gql(
        client,
        CREATE_USER_MUTATION,
        variables={
            "input": {
                "fullName": "Alice Morgan",
                "email": "alice@company.com",
                "role": "MANAGER",
                "department": "Engineering",
                "bio": "Engineering Manager",
                "avatarUrl": "https://cdn.example.com/alice.png",
            }
        },
        headers={"X-User-Role": "ADMIN"},
    )
    assert "errors" not in mgr_res, mgr_res
    manager = mgr_res["data"]["createUser"]

    reports_input = [
        {
            "fullName": "Bob Chen",
            "email": "bob@company.com",
            "role": "DEVELOPER",
            "department": "Engineering",
            "bio": "Backend Engineer",
            "avatarUrl": "https://cdn.example.com/bob.png",
            "managerId": manager["id"],
        },
        {
            "fullName": "Carol Patel",
            "email": "carol@company.com",
            "role": "DEVELOPER",
            "department": "Product",
            "bio": "Full-stack Engineer",
            "avatarUrl": "https://cdn.example.com/carol.png",
            "managerId": manager["id"],
        },
        {
            "fullName": "Dan Rivera",
            "email": "dan@company.com",
            "role": "VIEWER",
            "department": "HR",
            "bio": "People Ops Partner",
            "avatarUrl": "https://cdn.example.com/dan.png",
            "managerId": manager["id"],
        },
    ]

    reports: list[dict[str, Any]] = []
    for item in reports_input:
        res = await gql(
            client,
            CREATE_USER_MUTATION,
            variables={"input": item},
            headers={"X-User-Role": "ADMIN"},
        )
        assert "errors" not in res, res
        reports.append(res["data"]["createUser"])

    return manager, reports


@pytest.mark.asyncio
async def test_step1_and_step2_seed_and_payload_shaping(client: AsyncClient) -> None:
    """Demo Steps 1 & 2: create manager + 3 reports, then query 3 and 6 fields."""
    manager, reports = await seed_org_chart(client)
    assert manager["id"] == 1
    assert manager["managerId"] is None
    assert len(reports) == 3
    for report in reports:
        assert report["managerId"] == manager["id"]

    # 3-field mobile header selection
    mobile_res = await gql(
        client,
        """
        query {
          user(id: 1) {
            id
            fullName
            avatarUrl
          }
        }
        """,
    )
    assert "errors" not in mobile_res
    assert set(mobile_res["data"]["user"].keys()) == {"id", "fullName", "avatarUrl"}
    assert mobile_res["data"]["user"]["id"] == 1

    # 6-field HR portal selection
    hr_res = await gql(
        client,
        """
        query {
          user(id: 1) {
            email
            role
            department
            bio
            isActive
            createdAt
          }
        }
        """,
        headers={"X-User-Role": "ADMIN"},
    )
    assert "errors" not in hr_res
    assert set(hr_res["data"]["user"].keys()) == {
        "email",
        "role",
        "department",
        "bio",
        "isActive",
        "createdAt",
    }
    assert hr_res["data"]["user"]["email"] == "alice@company.com"

    # Unknown user returns null
    missing_res = await gql(client, "query { user(id: 9999) { id } }")
    assert "errors" not in missing_res
    assert missing_res["data"]["user"] is None


@pytest.mark.asyncio
async def test_step3_filters_and_pagination(client: AsyncClient) -> None:
    """Demo Step 3: dynamic AND filters, case-insensitive partial name, pagination."""
    await seed_org_chart(client)

    # Filter by department
    dept_res = await gql(
        client,
        'query { users(filter: { department: "Engineering" }) { id fullName } }',
    )
    assert [u["fullName"] for u in dept_res["data"]["users"]] == [
        "Alice Morgan",
        "Bob Chen",
    ]

    # Filter by role
    role_res = await gql(
        client,
        "query { users(filter: { role: DEVELOPER }) { id fullName } }",
    )
    assert [u["fullName"] for u in role_res["data"]["users"]] == [
        "Bob Chen",
        "Carol Patel",
    ]

    # Filter by mixed-case partial fullName
    name_res = await gql(
        client,
        'query { users(filter: { fullName: "mOrG" }) { id fullName } }',
    )
    assert [u["fullName"] for u in name_res["data"]["users"]] == ["Alice Morgan"]

    # Combined AND filters
    combo_res = await gql(
        client,
        """
        query {
          users(filter: { department: "Engineering", role: DEVELOPER, isActive: true }) {
            fullName
          }
        }
        """,
    )
    assert [u["fullName"] for u in combo_res["data"]["users"]] == ["Bob Chen"]

    # LIKE wildcard characters are treated literally (no false match-all)
    wildcard_res = await gql(
        client,
        'query { users(filter: { fullName: "%" }) { id } }',
    )
    assert wildcard_res["data"]["users"] == []

    # Non-overlapping pagination
    page1 = await gql(client, "query { users(limit: 2, offset: 0) { id } }")
    page2 = await gql(client, "query { users(limit: 2, offset: 2) { id } }")
    ids1 = [u["id"] for u in page1["data"]["users"]]
    ids2 = [u["id"] for u in page2["data"]["users"]]
    assert ids1 == [1, 2]
    assert ids2 == [3, 4]
    assert set(ids1).isdisjoint(ids2)

    # Limit capped at 100 succeeds; invalid offset / limit fail cleanly
    capped_res = await gql(client, "query { users(limit: 500, offset: 0) { id } }")
    assert "errors" not in capped_res
    assert len(capped_res["data"]["users"]) == 4

    bad_offset = await gql(client, "query { users(offset: -1) { id } }")
    assert "errors" in bad_offset
    assert "offset" in bad_offset["errors"][0]["message"].lower()

    bad_limit = await gql(client, "query { users(limit: 0) { id } }")
    assert "errors" in bad_limit
    assert "limit" in bad_limit["errors"][0]["message"].lower()


@pytest.mark.asyncio
async def test_step4_direct_reports_dataloader_batching(client: AsyncClient) -> None:
    """Demo Step 4: users + directReports executes exactly 2 SELECT queries."""
    await seed_org_chart(client)

    with capture_sql_queries() as queries:
        res = await gql(
            client,
            """
            query {
              users {
                id
                directReports {
                  id
                  fullName
                }
              }
            }
            """,
        )

    assert "errors" not in res, res
    selects = [q for q in queries if q.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 2, f"Expected 2 SELECT queries, got {len(selects)}: {selects}"
    assert "manager_id IN" in selects[1]

    by_id = {u["id"]: u["directReports"] for u in res["data"]["users"]}
    assert [r["fullName"] for r in by_id[1]] == [
        "Bob Chen",
        "Carol Patel",
        "Dan Rivera",
    ]
    assert by_id[2] == []
    assert by_id[3] == []
    assert by_id[4] == []


@pytest.mark.asyncio
async def test_step5_manager_dataloader_batching(client: AsyncClient) -> None:
    """Demo Step 5: nested manager lookup executes exactly 2 SELECT queries."""
    await seed_org_chart(client)

    with capture_sql_queries() as queries:
        res = await gql(
            client,
            """
            query {
              users {
                id
                manager {
                  id
                  fullName
                }
              }
            }
            """,
        )

    assert "errors" not in res, res
    selects = [q for q in queries if q.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 2, f"Expected 2 SELECT queries, got {len(selects)}: {selects}"
    assert "users.id IN" in selects[1]

    by_id = {u["id"]: u["manager"] for u in res["data"]["users"]}
    assert by_id[1] is None
    assert by_id[2]["id"] == 1
    assert by_id[3]["id"] == 1
    assert by_id[4]["id"] == 1


@pytest.mark.asyncio
async def test_steps6_7_8_email_masking_everywhere(client: AsyncClient) -> None:
    """Demo Steps 6, 7 & 8: email masking on top-level and nested paths."""
    await seed_org_chart(client)

    nested_query = """
    query {
      users {
        id
        email
        manager { id email }
        directReports { id email }
      }
    }
    """

    # Step 6: VIEWER without matching X-User-Id sees ***@hidden everywhere
    viewer_res = await gql(
        client, nested_query, headers={"X-User-Role": "VIEWER", "X-User-Id": "999"}
    )
    assert "errors" not in viewer_res
    for u in viewer_res["data"]["users"]:
        assert u["email"] == "***@hidden"
        if u["manager"] is not None:
            assert u["manager"]["email"] == "***@hidden"
        for report in u["directReports"]:
            assert report["email"] == "***@hidden"

    # Step 7: ADMIN sees all real emails (case-insensitive header value)
    admin_res = await gql(client, nested_query, headers={"X-User-Role": "admin"})
    assert "errors" not in admin_res
    emails_by_id = {u["id"]: u["email"] for u in admin_res["data"]["users"]}
    assert emails_by_id == {
        1: "alice@company.com",
        2: "bob@company.com",
        3: "carol@company.com",
        4: "dan@company.com",
    }
    assert admin_res["data"]["users"][1]["manager"]["email"] == "alice@company.com"

    # Step 8: VIEWER with X-User-Id: 1 sees only user 1's real email (incl. nested manager!)
    self_res = await gql(
        client, nested_query, headers={"X-User-Role": "VIEWER", "X-User-Id": "1"}
    )
    assert "errors" not in self_res
    by_id = {u["id"]: u for u in self_res["data"]["users"]}
    assert by_id[1]["email"] == "alice@company.com"
    assert by_id[2]["email"] == "***@hidden"
    assert by_id[2]["manager"]["email"] == "alice@company.com"
    for report in by_id[1]["directReports"]:
        assert report["email"] == "***@hidden"


@pytest.mark.asyncio
async def test_step9_update_my_profile_and_auth_errors(client: AsyncClient) -> None:
    """Demo Step 9: partial self-service update & missing/invalid X-User-Id."""
    manager, _ = await seed_org_chart(client)
    original_updated_at = manager["updatedAt"]

    # Ensure timestamp difference is observable
    await asyncio.sleep(0.02)

    # Update only bio -> avatarUrl must remain intact
    bio_only_res = await gql(
        client,
        """
        mutation {
          updateMyProfile(bio: "VP of Engineering") {
            id
            bio
            avatarUrl
            updatedAt
          }
        }
        """,
        headers={"X-User-Id": "1"},
    )
    assert "errors" not in bio_only_res, bio_only_res
    updated = bio_only_res["data"]["updateMyProfile"]
    assert updated["id"] == 1
    assert updated["bio"] == "VP of Engineering"
    assert updated["avatarUrl"] == "https://cdn.example.com/alice.png"
    assert updated["updatedAt"] != original_updated_at

    # Missing X-User-Id -> Authentication required
    no_header_res = await gql(
        client,
        'mutation { updateMyProfile(bio: "Hacked") { id } }',
    )
    assert "errors" in no_header_res
    assert no_header_res["errors"][0]["message"] == "Authentication required"

    # Non-numeric X-User-Id -> treated as missing
    bad_header_res = await gql(
        client,
        'mutation { updateMyProfile(bio: "Hacked") { id } }',
        headers={"X-User-Id": "not-a-number"},
    )
    assert "errors" in bad_header_res
    assert bad_header_res["errors"][0]["message"] == "Authentication required"

    # Unknown X-User-Id -> not found
    unknown_res = await gql(
        client,
        'mutation { updateMyProfile(bio: "Ghost") { id } }',
        headers={"X-User-Id": "9999"},
    )
    assert "errors" in unknown_res
    assert "not found" in unknown_res["errors"][0]["message"].lower()


@pytest.mark.asyncio
async def test_step10_deactivate_user_rbac_and_soft_delete(client: AsyncClient) -> None:
    """Demo Step 10: ADMIN soft-deletes user; VIEWER is rejected."""
    await seed_org_chart(client)

    # VIEWER rejected
    viewer_res = await gql(
        client,
        "mutation { deactivateUser(userId: 2) { id isActive } }",
        headers={"X-User-Role": "VIEWER"},
    )
    assert "errors" in viewer_res
    assert viewer_res["errors"][0]["message"] == "Admin role required"

    # ADMIN succeeds and keeps row + managerId link
    admin_res = await gql(
        client,
        "mutation { deactivateUser(userId: 2) { id isActive managerId } }",
        headers={"X-User-Role": "ADMIN"},
    )
    assert "errors" not in admin_res, admin_res
    assert admin_res["data"]["deactivateUser"] == {
        "id": 2,
        "isActive": False,
        "managerId": 1,
    }

    # Verify filter isActive: false returns only deactivated user
    inactive_res = await gql(
        client,
        "query { users(filter: { isActive: false }) { id } }",
    )
    assert [u["id"] for u in inactive_res["data"]["users"]] == [2]

    # Verify row still exists directly in PostgreSQL
    async with async_session_factory() as session:
        result = await session.execute(
            text("SELECT is_active, manager_id FROM users WHERE id = 2")
        )
        row = result.one()
        assert row.is_active is False
        assert row.manager_id == 1

    # Unknown userId -> not found
    not_found_res = await gql(
        client,
        "mutation { deactivateUser(userId: 9999) { id } }",
        headers={"X-User-Role": "ADMIN"},
    )
    assert "errors" in not_found_res
    assert "not found" in not_found_res["errors"][0]["message"].lower()


@pytest.mark.asyncio
async def test_create_user_validation_errors(client: AsyncClient) -> None:
    """Duplicate email (case-insensitive) and unknown managerId return clear errors."""
    await seed_org_chart(client)

    dup_res = await gql(
        client,
        CREATE_USER_MUTATION,
        variables={
            "input": {
                "fullName": "Alice Clone",
                "email": "ALICE@company.com",
                "role": "VIEWER",
                "department": "Engineering",
            }
        },
    )
    assert "errors" in dup_res
    assert "email" in dup_res["errors"][0]["message"].lower()

    bad_mgr_res = await gql(
        client,
        CREATE_USER_MUTATION,
        variables={
            "input": {
                "fullName": "Orphan User",
                "email": "orphan@company.com",
                "role": "VIEWER",
                "department": "Engineering",
                "managerId": 9999,
            }
        },
    )
    assert "errors" in bad_mgr_res
    assert "not found" in bad_mgr_res["errors"][0]["message"].lower()
