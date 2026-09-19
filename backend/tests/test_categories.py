import pytest

from app import db
from app.services.category_scanner import (
    load_category_matrix,
    next_query_for_category,
)


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_cat.db")
    db.init_db()
    yield


def test_category_matrix_loads_expected_categories():
    matrix = load_category_matrix()
    assert len(matrix) >= 20
    for required_slug in ["smartphones", "laptops", "electronics", "tvs", "audio", "gaming"]:
        assert required_slug in matrix
        data = matrix[required_slug]
        assert "display_name" in data
        assert "icon" in data
        assert "queries" in data
        assert len(data["queries"]) > 0


def test_query_rotation():
    queries = ["q1", "q2", "q3"]
    slug = "test_slug"
    q_first = next_query_for_category(slug, queries)
    q_second = next_query_for_category(slug, queries)
    q_third = next_query_for_category(slug, queries)
    q_fourth = next_query_for_category(slug, queries)

    assert q_first == "q1"
    assert q_second == "q2"
    assert q_third == "q3"
    assert q_fourth == "q1"


def test_category_db_persistence():
    db.upsert_category("smartphones", "Smartphones", "📱")
    cats = db.get_all_categories()
    assert len(cats) >= 1
    found = next((c for c in cats if c["slug"] == "smartphones"), None)
    assert found is not None
    assert found["display_name"] == "Smartphones"

    db.update_category_deal_count("smartphones", 42)
    cats_after = db.get_all_categories()
    found_after = next((c for c in cats_after if c["slug"] == "smartphones"), None)
    assert found_after["deal_count"] == 42
