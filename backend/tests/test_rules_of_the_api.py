from pathlib import Path

from backend.main import app

ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN = "evals"


def operations():
    for path, methods in app.openapi()["paths"].items():
        for method, operation in methods.items():
            yield path, method, operation


def optional_properties(schema):
    """Return the optional fields of a request model and of the models inside it."""
    if "$ref" in schema:
        name = schema["$ref"].split("/")[-1]
        model = app.openapi()["components"]["schemas"][name]
        optional = {
            f"{name}.{field}"
            for field in set(model["properties"]) - set(model.get("required", []))
        }
        for field in model["properties"].values():
            optional |= optional_properties(field)
        return optional
    return optional_properties(schema["items"]) if "items" in schema else set()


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
            schema = body["content"]["application/json"]["schema"]
            assert not optional_properties(schema), (path, method)
    assert seen == 26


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
