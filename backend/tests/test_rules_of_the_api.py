from pathlib import Path

from backend.main import app

ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN = "evals"


def operations():
    for path, methods in app.openapi()["paths"].items():
        for method, operation in methods.items():
            yield path, method, operation


def required_properties(schema_ref):
    name = schema_ref["$ref"].split("/")[-1]
    schema = app.openapi()["components"]["schemas"][name]
    return set(schema["properties"]), set(schema.get("required", []))


def test_every_operation_has_an_id_a_one_line_docstring_and_no_optional_inputs():
    seen = 0
    for path, method, operation in operations():
        seen += 1
        assert operation.get("operationId"), (path, method)
        description = operation.get("description", "")
        assert description, (path, method)
        assert "\n" not in description.strip(), (path, method)
        for parameter in operation.get("parameters", []):
            assert parameter["required"], (path, method, parameter["name"])
        body = operation.get("requestBody")
        if body:
            properties, required = required_properties(
                body["content"]["application/json"]["schema"]
            )
            assert properties == required, (path, method)
    assert seen == 25


def test_nothing_in_the_product_opens_the_answer_key():
    sources = [
        *ROOT.joinpath("backend").rglob("*.py"),
        *ROOT.joinpath("agent").rglob("*.py"),
        *ROOT.joinpath("backend", "instructions").glob("*.md"),
    ]
    offenders = [
        str(path)
        for path in sources
        if "tests" not in path.parts and FORBIDDEN in path.read_text(encoding="utf-8")
    ]
    assert offenders == []
