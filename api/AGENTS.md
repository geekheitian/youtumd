# api/ - FastAPI REST API

**Parent:** `../AGENTS.md`

## OVERVIEW

FastAPI application providing REST endpoints for asynchronous subtitle extraction and AI summarization jobs. Uses Celery + Redis for background task processing.

## STRUCTURE

```
api/
├── app.py              # FastAPI factory: create_app()
├── routes/
│   ├── health.py      # GET /health, GET /api/v1/health
│   ├── jobs.py        # GET /api/v1/jobs/{job_id}
│   ├── summaries.py   # POST /api/v1/youtube/summaries
│   └── youtube.py      # POST /api/v1/youtube/transcripts
├── models/
│   ├── status.py      # JobStatus enum
│   ├── transcript.py  # TranscriptRequest, TranscriptResponse
│   └── summary.py     # SummaryRequest, SummaryResponse
├── auth/
│   ├── dependencies.py # require_api_key()
│   └── rate_limit.py  # RateLimitMiddleware (NOT USED)
└── errors/
    ├── codes.py       # ErrorCode constants
    └── responses.py   # ErrorResponse model
```

## ENDPOINTS

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/health` | No | Simple health check |
| GET | `/api/v1/health` | No | Versioned health |
| GET | `/api/v1/jobs/{job_id}` | API Key | Get job status/result |
| POST | `/api/v1/youtube/transcripts` | API Key | Create transcript job |
| POST | `/api/v1/youtube/summaries` | API Key | Create summary job |

## CONVENTIONS

1. **Pydantic models** - All request/response use `BaseModel`
2. **APIRouter with prefix** - `/api/v1/` versioning
3. **Annotated dependency injection** - `Annotated[RuntimeConfig, Depends()]`
4. **Response model** - Explicit in route decorators
5. **ErrorResponse** - `{error, code, detail}` structure
6. **HTTP_202_ACCEPTED** - Async task creation returns 202
7. **HTTP status constants** - Use `fastapi.status.HTTP_*`

## ANTI-PATTERNS (KNOWN BUGS)

1. **Runtime dependency injection bug** - `runtime: Annotated[RuntimeConfig, None]` should use `Depends()`
2. **Nested session loop** - Redundant `for session in get_session()` inside outer loop
3. **Rate limiting not enabled** - `rate_limit.py` exists but not registered in `app.py`
4. **Inconsistent error style** - Mix of `HTTPException(detail={...})` vs `ErrorResponse`

## AUTHENTICATION

API Key via header: `X-API-Key: <key>` or query param: `?api_key=<key>`

## DOCKER

```bash
docker-compose up -d api
# Uses Dockerfile.api, uvicorn on port 8000
```
