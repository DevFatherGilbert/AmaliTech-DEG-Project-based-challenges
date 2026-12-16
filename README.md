# Idempotency Gateway

## Overview

The Idempotency Gateway is a FastAPI payment API that helps prevent duplicate charges when a client retries a request. It saves payment operations in PostgreSQL and uses a simulated provider for payment and status checks.

Clients send an `Idempotency-Key` header with each payment request. Reusing the same key and payment details returns the existing result. Reusing the key with different details returns an error.

## Architecture Diagram



```mermaid
flowchart TD
    Client[Client] -->|Payment request + Idempotency-Key| API[FastAPI]
    API --> Fingerprint[Generate payload fingerprint]
    Fingerprint --> Store[Look up idempotency key in PostgreSQL]
    Store --> KeyExists{Does the key exist?}

    KeyExists -->|No| NewPayment[Create payment record]
    NewPayment --> Provider[Process payment with provider]
    Provider --> SaveResult[Save payment outcome]
    SaveResult --> Response[Build payment response]

    KeyExists -->|Yes| Compare{Do fingerprints match?}
    Compare -->|No| Conflict[Return HTTP 409]
    Compare -->|Yes| Resolved{Is the payment resolved?}

    Resolved -->|Yes| ExistingResult[Retrieve existing payment result]
    ExistingResult --> Response

    Resolved -->|No| Reconcile[Reconcile original payment with provider]
    Reconcile --> UpdateResult[Update payment outcome]
    UpdateResult --> Response

    Response --> Client
    Conflict --> Client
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
|   \-- versions/
|-- app/
|   |-- api/
|   |-- database/
|   |-- models/
|   |-- schemas/
|   |-- services/
|   \-- utils/
|-- tests/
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
fastapi dev app/main.py
```

Open the API at [http://127.0.0.1:8000](http://127.0.0.1:8000) or use the interactive [Swagger documentation](http://127.0.0.1:8000/docs).

### Deploy on Render

Push the repository to GitHub and create a new Blueprint in Render. The included
`render.yaml` provisions a PostgreSQL database and a Python web service.

The deploy runs database migrations before starting the API:

```bash
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

Render exposes PostgreSQL through `DATABASE_URL`; the application converts
PostgreSQL URLs to SQLAlchemy's `postgresql+asyncpg` format automatically.

## API Documentation

### Process Payment

#### Endpoint

```http
POST /process-payment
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

If the provider's response is lost or uncertain, the payment stays in the database as unresolved. When the client retries with the same key, the API finds that payment and checks its original provider reference instead of sending another charge. A confirmed success or failure updates the existing record; if the provider still cannot confirm the result, the payment remains pending and the API returns `202 Accepted`. Reconciliation starts from a client request; there is no background loop.

### Payment Provider

The included provider is a simulator. It supports the API and tests without connecting to a real payment service.

## Bonus Requirement: In-Flight Request Handling

If a second request arrives with the same key while the first payment is still processing, it waits for that operation to finish. It then returns the saved result or the current unresolved status instead of starting another payment.

## Testing

Run the full test suite with:

```bash
python -m pytest -v
```

Run only the reconciliation tests with:

```bash
python -m pytest -v tests/test_reconciliation.py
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

The reconciliation tests cover recovery after an uncertain provider result, provider-confirmed success or failure, repeated retries, and the absence of automatic reconciliation at startup.
