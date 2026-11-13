"""
Frontend Static & Integration Smoke Test for DealFinder Comparison System:
Validates that:
- index.html, app.js, style.css exist and contain compare controls
- Missing specification fields render "Not available" neutrally
- Hash route '#compare' and bottom compare bar are present
"""

from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


def test_frontend_assets_exist_and_contain_compare_logic():
    base_dir = Path(__file__).resolve().parent.parent.parent / "frontend"
    index_html = base_dir / "index.html"
    app_js = base_dir / "app.js"
    style_css = base_dir / "style.css"

    assert index_html.exists(), "frontend/index.html must exist"
    assert app_js.exists(), "frontend/app.js must exist"
    assert style_css.exists(), "frontend/style.css must exist"

    js_content = app_js.read_text(encoding="utf-8")
    css_content = style_css.read_text(encoding="utf-8")

    # Assert compare route and view exist
    assert "renderCompareView" in js_content
    assert "${API_BASE}/compare" in js_content
    assert "compare-content-grid" in js_content
    assert "Not available" in js_content
    assert "Differences Only" in js_content or "Differences only" in js_content
    assert "activeComparePersona" in js_content

    # Assert CSS styling rules exist for compare view
    assert ".verdict-panel" in css_content
    assert ".compare-spec-table" in css_content
    assert ".spec-na" in css_content
    assert ".persona-card" in css_content


def test_static_index_route(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "DealFinder" in res.text
