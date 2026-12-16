# Idempotency Gateway

## Overview

The Idempotency Gateway is a FastAPI payment API that helps prevent duplicate charges when a client retries a request. It saves payment operations in PostgreSQL and uses a simulated provider for payment and status checks.

Clients send an `Idempotency-Key` header with each payment request. Reusing the same key and payment details returns the existing result. Reusing the key with different details returns an error.

## Architecture Diagram

```mermaid
flowchart TD
    Client[Client] -->|Payment request and key| API[FastAPI]
    API --> Store[Check PostgreSQL for the key]
    Store --> KeyExists{Does the key exist?}

    KeyExists -->|No| NewPayment[Save a new payment]
    NewPayment -->|Charge once| Provider[Payment provider simulator]
    Provider --> SaveResult[Save the payment outcome]
    SaveResult --> API

    KeyExists -->|Yes| SamePayload{Do the payload fingerprints match?}
    SamePayload -->|No| Conflict[Return HTTP 409]
    SamePayload -->|Yes| Completed{Is the result resolved?}
    Completed -->|Yes| ExistingResult[Return the saved result]
    Completed -->|No, on retry| Reconcile[Check the original payment with the provider]
    Reconcile -->|Confirmed or still unknown| SaveResult

    Conflict --> API
    ExistingResult --> API
    API -->|Payment response| Client
```

Reconciliation happens when a client retries with the same key. The API does not run a background reconciliation loop or send another charge for that payment.

## Technology Stack

- Python 3.11 or newer
- FastAPI and Pydantic for the API and request validation
- PostgreSQL, SQLAlchemy, and asyncpg for payment records
- Alembic for database migrations and Uvicorn to run the API
- A simulated payment provider
- Pytest, HTTPX, and Ruff for tests and code checks

## Project Structure

```text
.
|-- alembic/
|   |-- versions/
|   |   |-- 0001_create_idempotency_payments.py
|   |   \-- 0002_remove_cached_response_columns.py
|   |-- env.py
|   \-- script.py.mako
|-- app/
|   |-- api/
|   |   |-- __init__.py
|   |   \-- payments.py
|   |-- database/
|   |   |-- __init__.py
|   |   |-- base.py
|   |   \-- connection.py
|   |-- models/
|   |   |-- __init__.py
|   |   \-- payment.py
|   |-- schemas/
|   |   |-- __init__.py
|   |   \-- payment.py
|   |-- services/
|   |   |-- __init__.py
|   |   |-- payment_provider.py
|   |   |-- payment_service.py
|   |   \-- reconciliation_service.py
|   |-- utils/
|   |   |-- __init__.py
|   |   |-- error_handling.py
|   |   |-- fingerprint.py
|   |   \-- responses.py
|   |-- __init__.py
|   |-- config.py
|   |-- lifespan.py
|   \-- main.py
|-- tests/
|   |-- __init__.py
|   |-- conftest.py
|   |-- test_concurrency.py
|   |-- test_fingerprint.py
|   |-- test_payment_api.py
|   |-- test_payment_model.py
|   |-- test_reconciliation.py
|   \-- test_routes.py
|-- .env.example
|-- .gitignore
|-- LICENSE
|-- README.md
|-- alembic.ini
|-- pyproject.toml
\-- requirements.txt
```

## Setup Instructions

### Clone Repository

```bash
git clone https://github.com/DevFatherGilbert/AmaliTech-DEG-Project-based-challenges.git
cd AmaliTech-DEG-Project-based-challenges
```

### Create Virtual Environment

```bash
python -m venv .venv
```

### Activate Virtual Environment

Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

Linux or macOS:

```bash
source .venv/bin/activate
```

### Install Dependencies

```bash
python -m pip install -r requirements.txt
```

### Run Application

The application expects an existing PostgreSQL database with the project schema available.

```bash
python -m uvicorn app.main:app --reload
```

Open the API at `http://127.0.0.1:8000` or view the Swagger documentation at `http://127.0.0.1:8000/docs`.

## API Documentation

### Process Payment

#### Endpoint

```http
POST /process-payment_api
```

#### Required Header

```http
Idempotency-Key: payment-001
```

#### Request Body

```json
{
  "amount": 100,
  "currency": "GHS"
}
```

The amount must be greater than zero. Currency must be a three-letter alphabetic code. Currency is normalized to uppercase.

#### Successful Response

The first successful payment returns HTTP `200 OK`:

```json
{
  "success": true,
  "status_code": 200,
  "message": "Charged 100 GHS",
  "data": {
    "payment_reference": "PAY-A1B2C3D4E5F6",
    "amount": 100,
    "currency": "GHS",
    "payment_status": "SUCCESS"
  }
}
```

#### Duplicate Request

When a completed payment is sent again with the same key and payment details, the API returns the saved result and the `X-Cache-Hit: true` response header. It does not submit another charge.

#### Different Payload With Same Key

Using the same key with different payment details returns HTTP `409 Conflict`:

```json
{
  "success": false,
  "status_code": 409,
  "message": "Idempotency key already used for a different request body.",
  "data": null
}
```

The original payment is left unchanged, and no new charge is submitted.

#### Missing Idempotency Key

A missing or blank key returns HTTP `400 Bad Request`:

```json
{
  "success": false,
  "status_code": 400,
  "message": "Idempotency-Key header is required.",
  "data": null
}
```

Other responses use the same `success`, `status_code`, `message`, and `data` format:

| Situation | HTTP status | Response details |
| --- | --- | --- |
| Invalid request | `422` | Message is `Request validation failed.`; `data.errors` lists the invalid field and reason. |
| Confirmed provider failure | `502` | `data.payment_status` is `FAILED`; the message comes from the provider. |
| Provider result still unresolved | `202` | Message is `Payment outcome is being verified.`; data includes the reference and `PENDING_RECONCILIATION` status. |

## Design Decisions

### Request Hashing

The API creates a SHA-256 fingerprint from the normalized payment details. It compares this fingerprint when a key is reused, so the same key cannot silently refer to two different payment requests.

The key identifies the payment operation. The same payment details sent with a different key start a separate payment.

### Database Persistence

PostgreSQL stores each payment's key, fingerprint, reference, amount, currency, and status. The API builds its response from the saved payment record instead of storing a copy of the full response.

### Concurrency Handling

PostgreSQL allows only one payment record for each idempotency key. When requests with the same key arrive together, only one starts a charge; the others use the payment record already created.

### Reconciliation

If a provider result is uncertain, a retry with the same key checks the original payment reference. A confirmed result updates the existing record. If the provider still cannot confirm the outcome, the payment remains pending. Reconciliation never submits another charge.

### Payment Provider

The included provider is a simulator. It supports the API and tests without connecting to a real payment service.

## Bonus Requirement: In-Flight Request Handling

If a second request arrives with the same key while the first payment is still processing, it waits for that operation to finish. It then returns the saved result or the current unresolved status instead of starting another payment.

## Testing

Run the tests with:

```bash
python -m pytest -v
```

The test suite covers:

- Successful payment processing and saved payment data
- Replaying the same key and payload without another charge
- Rejecting a different payload with the same key
- Processing the same payload under different keys as separate payments
- Missing idempotency keys and invalid request data
- Concurrent requests using the same key
- Provider failures, uncertain outcomes, and retry-triggered reconciliation
- Request fingerprint normalization and matching
