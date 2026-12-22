from fastapi import APIRouter
from fastapi.responses import JSONResponse

from libs.version import get_package_version

router = APIRouter()


@router.get("/health")
def health():
    return JSONResponse(content={"status": "ok", "version": get_package_version()})


@router.get("/api/v1/health")
def health_v1():
    return JSONResponse(content={"status": "ok", "version": get_package_version()})
