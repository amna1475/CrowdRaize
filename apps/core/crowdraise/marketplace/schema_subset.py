"""The JSON Schema subset for agent inputs and outputs: one flat object of simple fields (MKT-F01).

The frontend builds the run form from it and the runner validates against it, so anything outside the subset is
refused with the path of the problem."""

import json
import re
from typing import Any

import jsonschema

MAX_PROPERTIES = 20
MAX_NAME = 64
MAX_BYTES = 32_768  # a schema is part of every run's prompt
TYPES = ("string", "number", "integer", "boolean")
ROOT_KEYS = frozenset({"type", "title", "description", "properties", "required"})
COMMON_KEYS = frozenset({"type", "enum", "title", "description", "default"})
LENGTH_KEYS = ("minLength", "maxLength")
RANGE_KEYS = ("minimum", "maximum")
_NUL = re.compile(r"(?<!\\)(?:\\\\)*\\u0000")  # an escaped NUL, not the text "\\u0000"


class SchemaSubsetError(ValueError):
    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}" if path else message)
        self.path = path


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _length(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _texts(node: dict[str, Any], path: str) -> None:
    for key in ("title", "description"):
        if key in node and not isinstance(node[key], str):
            raise SchemaSubsetError(f"{path}{key}", "must be text.")


def _unknown(node: dict[str, Any], allowed: frozenset[str], path: str) -> None:
    for key in node:
        if key not in allowed:
            raise SchemaSubsetError(f"{path}{key}", "is not supported.")


def _bounds(spec: dict[str, Any], keys: tuple[str, str], path: str) -> None:
    check, wanted = (_length, "a whole number, 0 or more") if keys == LENGTH_KEYS else (_number, "a number")
    for key in keys:
        if key in spec and not check(spec[key]):
            raise SchemaSubsetError(f"{path}{key}", f"must be {wanted}.")
    low, high = keys
    if low in spec and high in spec and spec[low] > spec[high]:
        raise SchemaSubsetError(f"{path}{low}", f"must not be greater than {high}.")


def _property(spec: Any, path: str) -> None:
    if not isinstance(spec, dict):
        raise SchemaSubsetError(path, "must be an object.")
    prefix = f"{path}."
    if "type" not in spec and "enum" not in spec:
        raise SchemaSubsetError(path, "needs a type or an enum.")
    kind = spec.get("type")
    if "type" in spec and (not isinstance(kind, str) or kind not in TYPES):
        raise SchemaSubsetError(f"{prefix}type", f"must be one of: {', '.join(TYPES)}.")
    allowed = COMMON_KEYS
    if kind == "string":
        allowed |= set(LENGTH_KEYS)
    elif kind in ("number", "integer"):
        allowed |= set(RANGE_KEYS)
    _unknown(spec, allowed, prefix)
    _texts(spec, prefix)
    _bounds(spec, LENGTH_KEYS, prefix)
    _bounds(spec, RANGE_KEYS, prefix)
    if "enum" in spec:
        _enum(spec, f"{prefix}enum")
    if "default" in spec and not _accepts(spec, spec["default"]):
        raise SchemaSubsetError(f"{prefix}default", "does not match the field's own rules.")


def _enum(spec: dict[str, Any], path: str) -> None:
    values = spec["enum"]
    if not isinstance(values, list) or not values:
        raise SchemaSubsetError(path, "must be a list with at least one value.")
    rules = {key: value for key, value in spec.items() if key != "enum"}
    for index, value in enumerate(values):
        if not isinstance(value, str | int | float | bool):
            raise SchemaSubsetError(f"{path}[{index}]", "must be text, a number, true or false.")
        if not _accepts(rules, value):
            raise SchemaSubsetError(f"{path}[{index}]", "does not match the field's own rules.")
        if jsonschema.Draft202012Validator({"enum": values[:index]}).is_valid(value):
            raise SchemaSubsetError(f"{path}[{index}]", "is a duplicate.")


def _accepts(spec: dict[str, Any], value: Any) -> bool:
    return bool(jsonschema.Draft202012Validator(spec).is_valid(value))


def _storable(schema: Any) -> None:
    """Postgres can't store NUL or half a surrogate pair in JSON, so refuse them here instead of failing on save."""
    try:
        text = json.dumps(schema, ensure_ascii=False, allow_nan=False)
        size = len(text.encode())
    except (ValueError, RecursionError):  # UnicodeEncodeError is a ValueError
        raise SchemaSubsetError("", "Contains characters or numbers that can't be stored.") from None
    if _NUL.search(text):
        raise SchemaSubsetError("", "Contains characters or numbers that can't be stored.")
    if size > MAX_BYTES:
        raise SchemaSubsetError("", f"Must be at most {MAX_BYTES} bytes.")


def validate(schema: Any) -> None:
    """Raise `SchemaSubsetError` (its text starts with the path) unless `schema` is inside the subset."""
    if not isinstance(schema, dict):
        raise SchemaSubsetError("", "Must be a JSON object.")
    _storable(schema)
    _unknown(schema, ROOT_KEYS, "")
    if schema.get("type") != "object":
        raise SchemaSubsetError("type", 'must be "object".')
    _texts(schema, "")
    properties = schema.get("properties")
    if not isinstance(properties, dict) or not 1 <= len(properties) <= MAX_PROPERTIES:
        raise SchemaSubsetError("properties", f"must have 1 to {MAX_PROPERTIES} fields.")
    for name, spec in properties.items():
        if not name.strip() or len(name) > MAX_NAME:
            raise SchemaSubsetError("properties", f"field names must be 1 to {MAX_NAME} characters.")
        _property(spec, f"properties.{name}")
    required = schema.get("required", [])
    if not isinstance(required, list) or not all(isinstance(name, str) for name in required):
        raise SchemaSubsetError("required", "must be a list of field names.")
    for index, name in enumerate(required):
        if name not in properties:
            raise SchemaSubsetError(f"required[{index}]", "is not one of the fields.")
    if len(set(required)) != len(required):
        raise SchemaSubsetError("required", "has a duplicate.")
    jsonschema.Draft202012Validator.check_schema(schema)
