from fastapi import FastAPI, HTTPException

from app.repository import analyze_repository
from app.discovery import discover_code_structure
from app.intelligence import analyze_code_intelligence
from app.feature_discovery import discover_feature_opportunities

app = FastAPI(
    title="Innodata AI Task Factory",
    description="Automated coding task generation and validation platform",
    version="0.5.0",
)


@app.get("/")
def home():
    return {
        "message": "Welcome to Innodata AI Task Factory",
        "status": "running",
    }


@app.get("/api/health")
def health():
    return {
        "status": "healthy",
        "product": "Innodata AI Task Factory",
        "version": "0.5.0",
    }


@app.get("/api/repository/analyze")
def repository_analysis():
    try:
        return analyze_repository()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.get("/api/repository/inventory")
def repository_inventory():
    try:
        return discover_code_structure()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.get("/api/repository/intelligence")
def repository_intelligence():
    try:
        return analyze_code_intelligence()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.get("/api/features/discover")
def feature_discovery():
    try:
        return discover_feature_opportunities()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))
import json
from pathlib import Path

from fastapi import HTTPException

from app.verification import verify_feature_candidates


@app.get("/api/ai/discovery-batch")
def get_discovery_batch():
    batch_file = (
        Path(__file__).resolve().parents[2]
        / "generated-tasks"
        / "discovery-batch.json"
    )

    if not batch_file.exists():
        raise HTTPException(
            status_code=404,
            detail="Discovery batch not found."
        )

    with batch_file.open("r", encoding="utf-8") as file:
        return json.load(file)


@app.get("/api/ai/verify-batch")
def verify_discovery_batch():
    batch_file = (
        Path(__file__).resolve().parents[2]
        / "generated-tasks"
        / "discovery-batch.json"
    )

    if not batch_file.exists():
        raise HTTPException(
            status_code=404,
            detail="Discovery batch not found."
        )

    with batch_file.open("r", encoding="utf-8") as file:
        discovery = json.load(file)

    return verify_feature_candidates(discovery["candidates"])

from app.task_generator import generate_task_packages


@app.post("/api/tasks/generate")
def generate_tasks():
    try:
        return generate_task_packages()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))
