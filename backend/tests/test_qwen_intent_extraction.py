"""
Test Suite for Strict Qwen3-8B Intent Extraction.
Verifies all 6 mandatory user test cases, generation call parameters,
and the post-generation validation layer.
"""
import json
from unittest.mock import MagicMock
import pytest

from app.ai.qwen_intent import (
    QWEN_INTENT_SYSTEM_PROMPT,
    EXACT_INTENT_SCHEMA,
    build_qwen_intent_prompt,
    build_qwen_intent_messages,
    generate_intent_with_qwen,
    safe_parse_json,
    validate_and_sanitize_intent,
)


def test_testcase_1_gaming_laptop_engineering_coding():
    """
    TEST 1:
    "I need a gaming laptop for engineering and coding under ₹60,000 with 16GB RAM and 512GB SSD."

    Expected:
    category = laptop
    subcategory = gaming laptop OR null
    budget_min = null
    budget_max = 60000
    RAM = 16GB
    SSD = 512GB
    use_cases = engineering, coding, gaming
    No invented CPU/GPU.
    """
    query = "I need a gaming laptop for engineering and coding under ₹60,000 with 16GB RAM and 512GB SSD."
    result = validate_and_sanitize_intent(None, query)

    print("\n--- TEST 1 RESULT ---")
    print(json.dumps(result, indent=2))

    assert result["category"] == "laptop"
    assert result["subcategory"] in ("gaming laptop", None)
    assert result["budget_min"] is None
    assert result["budget_max"] == 60000.0
    assert result["currency"] == "INR"

    # Required specs: 16GB RAM and 512GB SSD
    assert result["required_specs"].get("ram_min_gb") == 16
    assert result["required_specs"].get("storage_min_gb") == 512
    assert result["required_specs"].get("storage_type") == "SSD"

    # No invented CPU/GPU
    assert "cpu" not in result["required_specs"]
    assert "gpu" not in result["required_specs"]

    # Use cases
    for uc in ["engineering", "coding", "gaming"]:
        assert uc in result["use_cases"]


def test_testcase_2_college_coding_no_invented_specs():
    """
    TEST 2:
    "I need a laptop for college and coding under ₹50,000."

    Expected:
    category = laptop
    subcategory = null
    budget_min = null
    budget_max = 50000
    use_cases = engineering/college/coding only if explicitly present
    No invented RAM/SSD/CPU/GPU.
    """
    query = "I need a laptop for college and coding under ₹50,000."
    result = validate_and_sanitize_intent(None, query)

    print("\n--- TEST 2 RESULT ---")
    print(json.dumps(result, indent=2))

    assert result["category"] == "laptop"
    assert result["subcategory"] is None
    assert result["budget_min"] is None
    assert result["budget_max"] == 50000.0
    assert "college" in result["use_cases"]
    assert "coding" in result["use_cases"]

    # No invented RAM / SSD / CPU / GPU
    assert "ram_min_gb" not in result["required_specs"]
    assert "storage_min_gb" not in result["required_specs"]
    assert "cpu" not in result["required_specs"]
    assert "gpu" not in result["required_specs"]


def test_testcase_3_priority_order():
    """
    TEST 3:
    "I need a laptop mainly for gaming. Coding is secondary. Budget ₹70,000."

    Expected:
    category = laptop
    priority_order = [
      "gaming",
      "coding"
    ]
    budget_max = 70000
    """
    query = "I need a laptop mainly for gaming. Coding is secondary. Budget ₹70,000."
    result = validate_and_sanitize_intent(None, query)

    print("\n--- TEST 3 RESULT ---")
    print(json.dumps(result, indent=2))

    assert result["category"] == "laptop"
    assert result["budget_max"] == 70000.0
    assert result["budget_min"] is None
    assert result["priority_order"] == ["gaming", "coding"]


def test_testcase_4_budget_range():
    """
    TEST 4:
    "I need a laptop between ₹45,000 and ₹60,000."

    Expected:
    budget_min = 45000
    budget_max = 60000
    """
    query = "I need a laptop between ₹45,000 and ₹60,000."
    result = validate_and_sanitize_intent(None, query)

    print("\n--- TEST 4 RESULT ---")
    print(json.dumps(result, indent=2))

    assert result["category"] == "laptop"
    assert result["budget_min"] == 45000.0
    assert result["budget_max"] == 60000.0


def test_testcase_5_preferred_brand():
    """
    TEST 5:
    "I want an HP laptop under ₹60,000."

    Expected:
    preferred_brands = ["HP"]
    budget_max = 60000
    """
    query = "I want an HP laptop under ₹60,000."
    result = validate_and_sanitize_intent(None, query)

    print("\n--- TEST 5 RESULT ---")
    print(json.dumps(result, indent=2))

    assert result["category"] == "laptop"
    assert result["budget_max"] == 60000.0
    assert result["preferred_brands"] == ["HP"]
    assert result["excluded_brands"] == []


def test_testcase_6_excluded_brands():
    """
    TEST 6:
    "I don't want HP or Dell."

    Expected:
    excluded_brands = ["HP", "Dell"]
    """
    query = "I don't want HP or Dell."
    result = validate_and_sanitize_intent(None, query)

    print("\n--- TEST 6 RESULT ---")
    print(json.dumps(result, indent=2))

    assert "HP" in result["excluded_brands"]
    assert "Dell" in result["excluded_brands"]


def test_validation_layer_repairs_bad_model_output():
    """
    Validates that the post-generation validation layer cleans up:
    - Hallucinated CPU/GPU
    - budget_min set to 0 when user only gave maximum
    - Subcategory containing use cases
    - Category set to use case
    - Markdown ```json code blocks
    """
    user_query = "I need a laptop for college and coding under ₹50,000."

    raw_llm_json_with_hallucinations = """```json
    {
      "category": "coding",
      "subcategory": "Engineering & Coding",
      "budget_min": 0,
      "budget_max": 50000,
      "currency": "INR",
      "required_specs": {
        "cpu": "Intel Core i7-13700H",
        "gpu": "NVIDIA RTX 4060",
        "ram_min_gb": 16,
        "battery_life": "10 hours"
      },
      "use_cases": ["coding"],
      "preferred_brands": [],
      "excluded_brands": [],
      "priority_order": ["coding", "gaming"],
      "explicit_requirements": [],
      "missing_information": []
    }
    ```"""

    cleaned = validate_and_sanitize_intent(raw_llm_json_with_hallucinations, user_query)

    # 1. Category must not be a use case ("coding")
    assert cleaned["category"] == "laptop"

    # 2. Subcategory must not contain "Engineering & Coding"
    assert cleaned["subcategory"] is None

    # 3. budget_min must NOT be 0 when unspecified
    assert cleaned["budget_min"] is None
    assert cleaned["budget_max"] == 50000.0

    # 4. Invented CPU, GPU, RAM, battery must be purged
    assert "cpu" not in cleaned["required_specs"]
    assert "gpu" not in cleaned["required_specs"]
    assert "ram_min_gb" not in cleaned["required_specs"]
    assert "battery_life" not in cleaned["required_specs"]

    # 5. priority_order must be empty when user didn't specify priority
    assert cleaned["priority_order"] == []

    # 6. use_cases must contain college and coding
    assert "college" in cleaned["use_cases"]
    assert "coding" in cleaned["use_cases"]


def test_qwen_generation_call_signature():
    """
    Verifies Task 3:
    outputs = model.generate(
        **inputs,
        max_new_tokens=500,
        do_sample=False
    )
    Ensures do_sample=False, max_new_tokens=500, and NO temperature parameter is passed.
    """
    mock_model = MagicMock()
    mock_tokenizer = MagicMock()

    # Setup mock tokenizer output
    mock_tensor = MagicMock()
    mock_tensor.shape = [1, 10]
    mock_inputs = {"input_ids": mock_tensor}
    mock_tokenizer.return_value = mock_inputs

    # Setup mock model generate output
    mock_output_tokens = MagicMock()
    mock_model.generate.return_value = [[0] * 20]
    mock_tokenizer.decode.return_value = '{"category": "laptop"}'

    # Run generation
    query = "I need a gaming laptop under ₹60,000"
    generate_intent_with_qwen(mock_model, mock_tokenizer, query)

    # Assert model.generate was called with exact required parameters
    mock_model.generate.assert_called_once()
    call_kwargs = mock_model.generate.call_args.kwargs

    assert call_kwargs.get("do_sample") is False
    assert call_kwargs.get("max_new_tokens") == 500
    assert "temperature" not in call_kwargs, "temperature MUST NOT be passed when do_sample=False"
