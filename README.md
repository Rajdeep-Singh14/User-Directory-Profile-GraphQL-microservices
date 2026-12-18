# User Directory & Profile GraphQL Microservice

An asynchronous **FastAPI + Strawberry GraphQL + SQLAlchemy 2.0 (async) + asyncpg** microservice backed by **PostgreSQL**. It exposes a single `/graphql` endpoint (with GraphiQL enabled) so mobile apps, HR portals, admin dashboards, and org-chart consumers can fetch exactly the fields they need without REST endpoint sprawl, over-fetching, or N+1 SQL queries.

---

## Architecture & Request Flow

```text
API Gateway (handles auth, forwards X-User-Id & X-User-Role)
        │
        ▼
FastAPI (/graphql) ──► Strawberry context_getter (per request)
                            ├── AsyncSession (1 session per request)
                            ├── Gateway headers (X-User-Id, X-User-Role)
                            └── Fresh DataLoaders (manager, directReports)
                                    │
                                    ▼
                        Resolvers & Field Resolvers
                            ├── Query: user, users
                            ├── Mutation: createUser, updateMyProfile, deactivateUser
                            ├── DataLoader batching (WHERE id IN / WHERE manager_id IN)
                            └── Email masking in User.email field resolver
                                    │
                                    ▼
                             PostgreSQL (users)
```

1. The API Gateway authenticates callers and forwards `X-User-Id` and `X-User-Role`.
2. `app/context.py` builds a per-request context holding a request-scoped `AsyncSession`, parsed identity headers, and fresh DataLoaders.
3. Resolvers in `app/resolvers.py` run queries and mutations against PostgreSQL using SQLAlchemy 2.0 async.
4. Nested `manager` and `directReports` fields invoke per-request DataLoaders in `app/dataloaders.py`, batching SQL into **one `IN (...)` query per level**.
5. The `email` field resolver in `app/schemas.py` masks emails to `***@hidden` on every path (top-level and nested) unless the caller is `ADMIN` or owns the record.

> **Security note:** This service trusts `X-User-Id` and `X-User-Role` headers as forwarded by the API Gateway. In production, restrict direct network access so the service is reachable only through the gateway.

---

## Tech Stack

- **Language:** Python 3.11+
- **Web framework:** FastAPI + Uvicorn
- **GraphQL engine:** `strawberry-graphql[fastapi]` (GraphiQL enabled)
- **ORM & driver:** SQLAlchemy 2.0 Async + `asyncpg`
- **Database:** PostgreSQL
- **Configuration:** `pydantic-settings` + `.env`
- **Testing:** `pytest`, `pytest-asyncio`, `httpx`

---

## Project Structure

```text
├── app/
│   ├── __init__.py
│   ├── main.py          # FastAPI app, lifespan table init, and /graphql router
│   ├── config.py        # Pydantic Settings (DATABASE_URL, SQL_ECHO, MAX_PAGE_LIMIT)
│   ├── database.py      # AsyncEngine, AsyncSession factory, Base, init_db/dispose_db
│   ├── models.py        # SQLAlchemy User ORM model and Role enum
│   ├── schemas.py       # Strawberry types, enums, inputs, email masking, loader fields
│   ├── dataloaders.py   # Per-request manager & directReports DataLoaders
│   ├── context.py       # context_getter: DB session, gateway headers, DataLoaders
│   └── resolvers.py     # Query and Mutation resolvers + validation/error handling
├── tests/
│   └── test_graphql.py  # Integration tests covering all 10 PRD demo steps + SQL checks
├── requirements.txt     # Pinned dependency versions
├── .env.example         # Environment variable template (no real credentials)
├── .gitignore
└── README.md
```

---

## Setup & Installation

### 1. Create the PostgreSQL database

Make sure PostgreSQL is running locally, then create a database (for example, `user_directory`):

```sql
CREATE DATABASE user_directory;
```

### 2. Create a virtual environment and install dependencies

```bash
python -m venv .venv
```

Activate the virtual environment:

- **Windows (PowerShell):** `.\.venv\Scripts\Activate.ps1`
- **macOS / Linux:** `source .venv/bin/activate`

Install pinned packages:

```bash
pip install -r requirements.txt
```

### 3. Configure environment variables

Copy `.env.example` to `.env` and update `DATABASE_URL` with your local PostgreSQL credentials:

```bash
cp .env.example .env
```

Example `.env`:

```env
DATABASE_URL=postgresql+asyncpg://postgres:your_password@localhost:5432/user_directory
SQL_ECHO=true
MAX_PAGE_LIMIT=100
```

| Variable | Description | Default |
| --- | --- | --- |
| `DATABASE_URL` | Async SQLAlchemy URL (`postgresql+asyncpg://...`) | Required |
| `SQL_ECHO` | Log generated SQL statements to console (`true` for demo) | `false` |
| `MAX_PAGE_LIMIT` | Maximum `limit` enforced by the `users` query | `100` |

### 4. Start the service

Tables are automatically created at startup via `Base.metadata.create_all` in the FastAPI lifespan handler.

```bash
uvicorn app.main:app --reload
```

Open GraphiQL in your browser:

`http://localhost:8000/graphql`

---

## GraphQL Operations & Examples

### Seed Data (`createUser` — Demo Step 1)

Create a manager first, then 3 direct reports using the returned manager `id`:

```graphql
mutation CreateManager {
  createUser(input: {
    fullName: "Alice Morgan"
    email: "alice@company.com"
    role: MANAGER
    department: "Engineering"
    bio: "Engineering Manager"
    avatarUrl: "https://cdn.example.com/alice.png"
  }) {
    id
    fullName
    role
    managerId
  }
}

mutation CreateReport1 {
  createUser(input: {
    fullName: "Bob Chen"
    email: "bob@company.com"
    role: DEVELOPER
    department: "Engineering"
    bio: "Backend Engineer"
    avatarUrl: "https://cdn.example.com/bob.png"
    managerId: 1
  }) {
    id
    fullName
    managerId
  }
}
```

### Client-Specific Payload Shaping (`user` — Demo Step 2)

Mobile header (3 fields):

```graphql
query MobileCard {
  user(id: 1) {
    id
    fullName
    avatarUrl
  }
}
```

HR portal (6 fields):

```graphql
query HrProfile {
  user(id: 1) {
    email
    role
    department
    bio
    isActive
    createdAt
  }
}
```

### Dynamic Filtering & Pagination (`users` — Demo Step 3)

Filters combine with `AND`. `fullName` performs a case-insensitive partial match (`ILIKE`). `limit` is capped at `100` and `offset` must be `>= 0`.

```graphql
query FilteredUsers {
  users(
    filter: {
      department: "Engineering"
      role: DEVELOPER
      isActive: true
      fullName: "bOb"
    }
    limit: 10
    offset: 0
  ) {
    id
    fullName
    role
    department
  }
}
```

### Batched Org Hierarchy (`directReports` & `manager` — Demo Steps 4 & 5)

With `SQL_ECHO=true`, each query below executes **2 SELECT statements total** rather than N+1:

```graphql
query OrgDirectReports {
  users {
    id
    directReports {
      id
      fullName
    }
  }
}
```
Console shows one `SELECT ... FROM users` and one `SELECT ... FROM users WHERE users.manager_id IN (...)`.

```graphql
query OrgManagers {
  users {
    id
    manager {
      id
      fullName
    }
  }
}
```
Console shows one `SELECT ... FROM users` and one `SELECT ... FROM users WHERE users.id IN (...)`.

### Gateway Header Authorization Testing (Demo Steps 6–10)

In GraphiQL, open the **Headers** panel and send JSON headers:

- **Step 6 — VIEWER querying another user's email:**
  Headers: `{"X-User-Role": "VIEWER"}`
  Result: `email` returns `"***@hidden"` (including nested `manager.email` and `directReports.email`).

- **Step 7 — ADMIN querying emails:**
  Headers: `{"X-User-Role": "ADMIN"}`
  Result: `email` returns real email addresses.

- **Step 8 — VIEWER querying own record:**
  Headers: `{"X-User-Role": "VIEWER", "X-User-Id": "1"}`
  Result: user `1`'s `email` returns the real email; all other users return `"***@hidden"`.

- **Step 9 — Self-service profile update (`updateMyProfile`):**
  Headers: `{"X-User-Id": "1"}`
  ```graphql
  mutation UpdateProfile {
    updateMyProfile(bio: "VP of Engineering", avatarUrl: "https://cdn.example.com/alice-v2.png") {
      id
      bio
      avatarUrl
      updatedAt
    }
  }
  ```
  Calling without `X-User-Id` (or with a non-numeric value) returns `"Authentication required"`. Only provided arguments are updated; omitted fields stay unchanged.

- **Step 10 — Soft delete (`deactivateUser`, ADMIN only):**
  Headers: `{"X-User-Role": "ADMIN"}`
  ```graphql
  mutation Deactivate {
    deactivateUser(userId: 2) {
      id
      isActive
      managerId
    }
  }
  ```
  Sets `is_active = false` while keeping the row and reporting links intact. Calling as `VIEWER` or without `ADMIN` returns `"Admin role required"`.

---

## How DataLoaders Prevent N+1 Queries

- ORM relationship attributes are intentionally omitted from `app/models.py` to avoid async `MissingGreenlet` lazy-loading failures.
- `create_user_loaders(session)` in `app/dataloaders.py` creates fresh `manager_loader` and `direct_reports_loader` instances **per request**.
- Both loaders deduplicate requested keys for SQL `IN (...)` clauses and map query results back into the **exact order of the input keys**, returning `None` or `[]` when no rows match.

---

## Running Automated Tests

The integration test suite runs against real PostgreSQL (no mocks or SQLite substitutes) and verifies all 10 PRD demo steps plus SQL query counts.

> **Warning:** The test fixture runs `TRUNCATE TABLE users RESTART IDENTITY CASCADE` before each test. Point `TEST_DATABASE_URL` to a dedicated test database if you want to keep development data intact.

```bash
# Using .env DATABASE_URL
pytest -v

# Or using a dedicated test database
TEST_DATABASE_URL=postgresql+asyncpg://postgres:your_password@localhost:5432/user_directory_test pytest -v
```

---

## Acceptance Criteria Checklist

- [x] `createUser` creates manager and direct reports with `managerId` links
- [x] `user(id)` returns only the requested fields (3-field and 6-field selections)
- [x] `users(filter, limit, offset)` supports AND filtering, case-insensitive `ILIKE`, stable pagination, `limit` cap of 100, and non-negative `offset`
- [x] `directReports` batches via a single `WHERE manager_id IN (...)` query
- [x] `manager` batches via a single `WHERE id IN (...)` query
- [x] Email masking returns `***@hidden` for non-admin non-owners across all nested paths
- [x] `ADMIN` sees real emails
- [x] Record owner (`X-User-Id`) sees their own real email even as `VIEWER`
- [x] `updateMyProfile` updates only provided fields on `X-User-Id`; rejects missing/invalid headers
- [x] `deactivateUser` performs soft delete (`is_active = false`) for `ADMIN` only
