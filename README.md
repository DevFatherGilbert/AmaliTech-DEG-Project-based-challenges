# Idempotency Gateway

A FastAPI payment API that protects against duplicate charges when clients retry requests after a timeout or a lost response. It stores payment operations in PostgreSQL and checks uncertain provider results when a client retries with the same idempotency key.

The included payment provider is a simulator. It supports charging and status lookups for the project's API and tests.

## Payment request flow

Each payment request has two separate identifiers:

- **Idempotency key:** identifies one client operation. The client sends it in the `Idempotency-Key` header.
- **Payload fingerprint:** identifies the normalized request body. The application calculates it with SHA-256 and stores it separately from the key.

Before calculating a fingerprint, the application normalizes the amount to two decimal places and trims and uppercases the currency. It then serializes the request as compact JSON with sorted keys and hashes that text with SHA-256. The key is not included in the fingerprint.

The key is looked up in PostgreSQL. The fingerprint decides whether a repeated key represents the same request:

| Request | Behavior |
| --- | --- |
| New key | Reserve a `PROCESSING` payment row, then send one charge to the provider. Save the result in the same row. |
| Existing key and matching fingerprint | Reuse the existing payment. Return its completed result or reconcile it if its outcome is unresolved. |
| Existing key and different fingerprint | Reject the request with HTTP `409 Conflict`. The existing payment is left unchanged and no new charge is sent. |
| Different key and matching fingerprint | Treat it as a new payment. The key identifies the operation, so an identical payload with a different key is not a duplicate request. |

### Payment flow diagram

```mermaid
flowchart TD
    Client[Client] --> API[FastAPI application]
    API --> Service[PaymentService]
    Service --> Normalize[Validate and normalize payment payload]
    Normalize --> Fingerprint[Create SHA-256 payload fingerprint]
    Fingerprint --> Database[(PostgreSQL: look up idempotency key)]
    Database --> Lookup{Does this idempotency key exist?}

    Lookup -->|No: new key, including same payload under another key| Reserve[Insert PROCESSING row with key and fingerprint]
    Reserve --> Charge[Send one charge using the saved payment reference]
    Charge --> Provider[Payment Provider]
    Provider --> ChargeResult{Charge result}
    ChargeResult -->|SUCCESS| SaveSuccess[Save SUCCEEDED]
    ChargeResult -->|FAILED| SaveFailure[Save FAILED]
    ChargeResult -->|UNKNOWN or timeout| SavePending[Save PENDING_RECONCILIATION]
    SaveSuccess --> Response[Build HTTP response]
    SaveFailure --> Response
    SavePending --> Response

    Lookup -->|Yes| Compare{Does the stored fingerprint match?}
    Compare -->|No| Conflict[Return HTTP 409 Conflict]
    Compare -->|Yes| Terminal{Is the payment SUCCEEDED or FAILED?}
    Terminal -->|Yes| ExistingResult[Return result from the existing payment]
    ExistingResult --> Response
    Terminal -->|No: unresolved| Reconcile[PaymentService calls ReconciliationService on retry]
    Reconcile --> Fresh{Is PROCESSING payment still fresh?}
    Fresh -->|Yes| Wait[Wait and check the existing payment again]
    Wait --> WaitStatus{Current payment status?}
    WaitStatus -->|SUCCEEDED or FAILED| ExistingResult
    WaitStatus -->|Still PROCESSING| Wait
    WaitStatus -->|PENDING_RECONCILIATION| Reconcile
    Fresh -->|No, or status is PENDING_RECONCILIATION| ProviderLookup[Look up the original payment reference]
    ProviderLookup --> ProviderStatus[Payment Provider]
    ProviderStatus --> LookupResult{Lookup result}
    LookupResult -->|SUCCESS| ReconciledSuccess[Save SUCCEEDED]
    LookupResult -->|FAILED| ReconciledFailure[Save FAILED]
    LookupResult -->|UNKNOWN or lookup error| KeepPending[Leave payment unresolved]
    ReconciledSuccess --> Response
    ReconciledFailure --> Response
    KeepPending --> Response

    Response --> Client
```

When concurrent requests use the same key, PostgreSQL's unique constraint and insert-on-conflict handling allow only one request to reserve and charge the payment. Other requests use the record created by that request.

## Payment reconciliation

A timeout does not prove that a charge failed. The provider may have completed the payment even if the API did not receive its response. The application keeps this operation as `PENDING_RECONCILIATION` instead of charging it again.

Reconciliation is triggered by a client retry with the **same** idempotency key:

1. `PaymentService` finds the unresolved payment in PostgreSQL.
2. It calls `ReconciliationService` with that key.
3. `ReconciliationService` checks the provider using the payment's original reference.
4. A confirmed success or failure updates the existing database row.
5. If the provider reports an unknown result, or the lookup fails, the row remains unresolved and the API returns HTTP `202 Accepted`.

Reconciliation only looks up the payment. It never submits another charge. A recent `PROCESSING` record is given time to finish before the service treats it as stale and checks with the provider. There is no periodic reconciliation loop.

## API

### `POST /process-payment_api`

Required header:

```http
Idempotency-Key: payment-123
```

Request body:

```json
{
  "amount": 300,
  "currency": "USD"
}
```

The amount must be greater than zero. Currency must be a three-letter alphabetic code. Currency is normalized to uppercase.

All handled payment responses use this format:

```json
{
  "success": true,
  "status_code": 200,
  "message": "Charged 300 USD",
  "data": {
    "payment_reference": "PAY-A1B2C3D4E5F6",
    "amount": 300,
    "currency": "USD",
    "payment_status": "SUCCESS"
  }
}
```

| Case | HTTP status | Response details |
| --- | --- | --- |
| Provider confirms success | `200` | `success` is `true`; data includes the reference, amount, currency, and `SUCCESS` status. |
| Same key and same completed request | `200` | Returns the existing payment result and includes `X-Cache-Hit: true`. |
| Same key with different payment details | `409` | `success` is `false`; the message explains that the key was already used for a different request body. |
| Missing or blank idempotency key | `400` | `success` is `false`; message is `Idempotency-Key header is required.` |
| Invalid payment body | `422` | `success` is `false`; `data.errors` lists the invalid field and reason. |
| Provider confirms failure | `502` | `success` is `false`; data includes `payment_status: FAILED`. |
| Provider outcome is unresolved | `202` | `success` is `true`; data includes the payment reference and `PENDING_RECONCILIATION` status. |

#### Repeated request

When the same completed request is sent again, the response body contains the same payment result and the response includes this header:

```http
X-Cache-Hit: true
```

#### Same key with a different payload

```json
{
  "success": false,
  "status_code": 409,
  "message": "Idempotency key already used for a different request body.",
  "data": null
}
```

#### Missing idempotency key

```json
{
  "success": false,
  "status_code": 400,
  "message": "Idempotency-Key header is required.",
  "data": null
}
```

#### Confirmed provider failure

```json
{
  "success": false,
  "status_code": 502,
  "message": "Insufficient funds",
  "data": {
    "payment_status": "FAILED"
  }
}
```

#### Unresolved provider outcome

```json
{
  "success": true,
  "status_code": 202,
  "message": "Payment outcome is being verified.",
  "data": {
    "payment_reference": "PAY-A1B2C3D4E5F6",
    "payment_status": "PENDING_RECONCILIATION"
  }
}
```

Example validation error:

```json
{
  "success": false,
  "status_code": 422,
  "message": "Request validation failed.",
  "data": {
    "errors": [
      {
        "field": "amount",
        "reason": "Amount must be greater than zero."
      }
    ]
  }
}
```

The database stores the payment operation and its status, not a copy of the HTTP response body. Responses are built from the saved payment fields and current provider result where needed.

## Project structure

```text
.
├── alembic/
│   ├── versions/
│   │   ├── 0001_create_idempotency_payments.py
│   │   └── 0002_remove_cached_response_columns.py
│   ├── env.py
│   └── script.py.mako
├── app/
│   ├── __init__.py
│   ├── lifespan.py
│   ├── api/
│   │   ├── __init__.py
│   │   └── payments.py
│   ├── database/
│   │   ├── __init__.py
│   │   ├── base.py
│   │   └── connection.py
│   ├── models/
│   │   ├── __init__.py
│   │   └── payment.py
│   ├── schemas/
│   │   ├── __init__.py
│   │   └── payment.py
│   ├── services/
│   │   ├── __init__.py
│   │   ├── payment_provider.py
│   │   ├── payment_service.py
│   │   └── reconciliation_service.py
│   ├── utils/
│   │   ├── __init__.py
│   │   ├── error_handling.py
│   │   ├── fingerprint.py
│   │   └── responses.py
│   ├── config.py
│   └── main.py
├── tests/
│   ├── __init__.py
│   ├── conftest.py
│   ├── test_concurrency.py
│   ├── test_fingerprint.py
│   ├── test_payment_api.py
│   ├── test_payment_model.py
│   ├── test_reconciliation.py
│   └── test_routes.py
├── .env.example
├── .gitignore
├── LICENSE
├── alembic.ini
├── pyproject.toml
├── requirements.txt
└── README.md
```

| Location | Responsibility |
| --- | --- |
| `app/main.py` | Creates the FastAPI application and includes the payment router. |
| `app/lifespan.py` | Creates the database engine and payment services at startup, then closes the engine at shutdown. |
| `app/api/` | Defines the payment endpoint and connects it to shared helpers. |
| `app/database/` | Defines SQLAlchemy metadata and async engine/session helpers. |
| `app/models/` | Defines the SQLAlchemy payment table and payment status values. |
| `app/schemas/` | Validates payment request data and defines the response format. |
| `app/services/` | Handles idempotency and payment processing, provider simulation, and reconciliation. |
| `app/utils/` | Normalizes and fingerprints payloads, builds API responses, and formats API errors. |
| `alembic/` | Contains database migration configuration and revisions. |
| `tests/` | Tests API responses, fingerprinting, persistence, concurrency, and reconciliation. |

## Technology

The declared lower bounds are taken from `pyproject.toml`; PostgreSQL itself has no version pinned by this project.

| Technology | Use | Declared version |
| --- | --- | --- |
| Python | Application language | 3.11 or newer |
| FastAPI | HTTP API and request handling | `>=0.115.0` |
| Pydantic | Request validation and response schemas | `>=2.9.0` |
| PostgreSQL | Persistent payment and idempotency records | Not pinned |
| SQLAlchemy async | ORM and database access | `>=2.0.35` |
| asyncpg | Async PostgreSQL driver | `>=0.30.0` |
| Alembic | Database schema migrations | `>=1.14.0` |
| SHA-256 | Payload fingerprint algorithm, provided by Python's `hashlib` | Python standard library |
| Pytest | Automated test runner | `>=8.3.0` |
| HTTPX | Async HTTP client used by API tests | `>=0.27.0` |
| Ruff | Linting | `>=0.8.0` |
| Uvicorn | ASGI server | `>=0.32.0` |

## Design decisions

- The idempotency key identifies one attempted operation, so a retry can find its existing payment.
- The fingerprint checks that the client reused that key with the same normalized request details.
- A key cannot be reused with a different payload because doing so would make the original operation ambiguous.
- Identical payloads with different keys are separate operations by design.
- A unique database constraint and PostgreSQL insert-on-conflict handling prevent concurrent requests from creating multiple payment records for one key.
- Reconciliation is needed because network errors can hide a provider's successful charge.
- Reconciliation checks the original provider reference and never submits another charge.
- Payment and reconciliation logic live in services so the API route can focus on validating a request and returning a response.

## Tests and linting

The tests cover new payments, successful replays, conflicting payloads, identical payloads under different keys, request validation, concurrent requests, payment persistence, provider failures, uncertain outcomes, and retry-triggered reconciliation. A route test verifies that `/health` is no longer registered.

Run the test suite and lint checks with:

```bash
.venv\Scripts\python.exe -m pytest -v
.venv\Scripts\python.exe -m ruff check .
```

To run the API with Uvicorn:

```bash
uvicorn app.main:app --reload
```
