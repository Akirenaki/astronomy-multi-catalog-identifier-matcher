"""Tests for downloadable object data."""

import os
from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import AsyncMock

import pytest_asyncio
from fastapi.testclient import TestClient
from openpyxl import load_workbook

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./astronomy_test_cache.db")

from app.database import engine, init_db
from app.main import app
from app.models import Base, IdentifierRecord, ObjectRecord, PlanetRecord


@pytest_asyncio.fixture(autouse=True)
async def _init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await init_db()
    yield


def _sample_object() -> ObjectRecord:
    return ObjectRecord(
        simbad_main_id="51 Peg",
        query_text="51 Peg",
        ra_deg=344.3666,
        dec_deg=20.7688,
        otype="Star",
        spectral_type="G2IV",
        resolution_state="RESOLVED",
        planets_lookup_failed=False,
        planet_list_complete=True,
        resolved_at=datetime(2025, 1, 2, tzinfo=timezone.utc),
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        identifiers=[
            IdentifierRecord(
                catalog="HD",
                identifier="HD 217014",
                matched_exoplanet_archive=True,
            )
        ],
        planets=[
            PlanetRecord(
                pl_name="51 Peg b",
                pl_letter="b",
                planet_radius_earth=13.8,
                orbital_period_days=4.23,
                discovery_year=1995,
                discovery_method="Radial Velocity",
                archive_hostname="51 Peg",
            )
        ],
    )


def _mock_object_lookup(monkeypatch):
    monkeypatch.setattr(
        "app.main.get_object_by_simbad_id",
        AsyncMock(return_value=_sample_object()),
    )


def test_result_page_shows_section_downloads_and_full_workbook(monkeypatch):
    _mock_object_lookup(monkeypatch)

    with TestClient(app) as client:
        response = client.get("/object/51%20Peg")

    assert response.status_code == 200
    assert "/download/identifiers.xlsx" in response.text
    assert "/download/identifiers.csv" in response.text
    assert "/download/planets.xlsx" in response.text
    assert "/download/planets.csv" in response.text
    assert "/download/all.xlsx" in response.text


def test_section_downloads_include_expected_data(monkeypatch):
    _mock_object_lookup(monkeypatch)

    with TestClient(app) as client:
        identifiers = client.get("/object/51%20Peg/download/identifiers.csv")
        planets = client.get("/object/51%20Peg/download/planets.xlsx")

    assert identifiers.status_code == 200
    assert "attachment; filename=\"51_Peg-identifiers.csv\"" in identifiers.headers["content-disposition"]
    assert identifiers.content.decode("utf-8-sig").splitlines() == [
        "Catalog,Identifier,NASA hostname match",
        "HD,HD 217014,Match",
    ]

    assert planets.status_code == 200
    workbook = load_workbook(BytesIO(planets.content), read_only=True)
    assert workbook.sheetnames == ["Planetary System"]
    assert list(workbook["Planetary System"].values) == [
        ("Planet", "Radius (Earths)", "Period (days)", "Discovered", "Method", "Archive hostname"),
        ("51 Peg b", 13.8, 4.23, 1995, "Radial Velocity", "51 Peg"),
    ]


def test_full_record_download_is_a_multi_sheet_workbook(monkeypatch):
    _mock_object_lookup(monkeypatch)

    with TestClient(app) as client:
        response = client.get("/object/51%20Peg/download/all.xlsx")

    assert response.status_code == 200
    workbook = load_workbook(BytesIO(response.content), read_only=True)
    assert workbook.sheetnames == ["Object", "Identifiers", "Planetary System"]
    assert list(workbook["Object"].values)[0] == ("Field", "Value")
    assert list(workbook["Identifiers"].values)[1] == ("HD", "HD 217014", "Match")
    assert list(workbook["Planetary System"].values)[1][0] == "51 Peg b"


def test_exports_keep_untrusted_identifier_values_as_text(monkeypatch):
    obj = _sample_object()
    obj.identifiers[0].identifier = "=1+1"
    monkeypatch.setattr("app.main.get_object_by_simbad_id", AsyncMock(return_value=obj))

    with TestClient(app) as client:
        csv_response = client.get("/object/51%20Peg/download/identifiers.csv")
        xlsx_response = client.get("/object/51%20Peg/download/identifiers.xlsx")

    assert "'=1+1" in csv_response.content.decode("utf-8-sig")
    workbook = load_workbook(BytesIO(xlsx_response.content), read_only=False)
    identifier_cell = workbook["Identifiers"]["B2"]
    assert identifier_cell.value == "=1+1"
    assert identifier_cell.data_type == "s"
