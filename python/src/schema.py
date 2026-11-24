import copy
import json
import re

_MISSING = object()


def _path(parts):
    rendered = ""
    for part in parts:
        if isinstance(part, int):
            rendered += f"[{part}]"
        else:
            rendered += part if not rendered else f".{part}"
    return rendered


def _received(value):
    if value is _MISSING:
        return "undefined"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, (int, float)):
        return "number"
    return type(value).__name__


def _fail(errors, message):
    errors.append(message)


def validate(schema, value, path=(), errors=None, apply=True):
    errors = [] if errors is None else errors
    if "const" in schema and (value is _MISSING or value != schema["const"]):
        expected = "true" if schema["const"] is True else json.dumps(schema["const"])
        _fail(errors, f"Invalid input: expected {expected} at {_path(path)}")
        return value
    if value is _MISSING:
        if "default" in schema and apply:
            value = copy.deepcopy(schema["default"])
        else:
            expected = schema.get("type", "value")
            _fail(errors, f"Invalid input: expected {expected}, received undefined at {_path(path)}")
            return value
    expected = schema.get("type")
    if expected == "object":
        if not isinstance(value, dict):
            _fail(errors, f"Invalid input: expected object, received {_received(value)} at {_path(path)}")
            return value
        properties = schema.get("properties") or {}
        cleaned = {}
        for key, child in properties.items():
            if key not in value:
                if "default" in child:
                    cleaned[key] = validate(child, copy.deepcopy(child["default"]), (*path, key), errors)
                elif key in (schema.get("required") or []):
                    validate(child, _MISSING, (*path, key), errors, apply=False)
            else:
                cleaned[key] = validate(child, value[key], (*path, key), errors)
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in properties:
                    _fail(errors, f'Unrecognized key: "{key}"')
        return cleaned
    if expected == "array":
        if not isinstance(value, list):
            _fail(errors, f"Invalid input: expected array, received {_received(value)} at {_path(path)}")
            return value
        if "minItems" in schema and len(value) < schema["minItems"]:
            _fail(errors, f"Too small: expected array to have >={schema['minItems']} items at {_path(path)}")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            _fail(errors, f"Too big: expected array to have <={schema['maxItems']} items at {_path(path)}")
        return [validate(schema.get("items") or {}, item, (*path, index), errors) for index, item in enumerate(value)]
    if expected == "string":
        if not isinstance(value, str):
            _fail(errors, f"Invalid input: expected string, received {_received(value)} at {_path(path)}")
            return value
        if "minLength" in schema and len(value) < schema["minLength"]:
            _fail(errors, f"Too small: expected string to have >={schema['minLength']} characters at {_path(path)}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            _fail(errors, f"Too big: expected string to have <={schema['maxLength']} characters at {_path(path)}")
        if "enum" in schema and value not in schema["enum"]:
            options = "|".join(json.dumps(item) for item in schema["enum"])
            _fail(errors, f"Invalid option: expected one of {options} at {_path(path)}")
        elif schema.get("format") == "email" and "pattern" in schema and re.fullmatch(schema["pattern"], value) is None:
            _fail(errors, f"Invalid email address at {_path(path)}")
        elif schema.get("format") == "date-time" and "pattern" in schema and re.fullmatch(schema["pattern"], value) is None:
            _fail(errors, f"Invalid ISO datetime at {_path(path)}")
        elif "pattern" in schema and schema.get("format") not in {"email", "date-time"} and re.fullmatch(schema["pattern"], value) is None:
            _fail(errors, f"Invalid string: must match pattern /{schema['pattern']}/ at {_path(path)}")
        return value
    if expected == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            received = "number" if isinstance(value, float) else _received(value)
            _fail(errors, f"Invalid input: expected int, received {received} at {_path(path)}")
            return value
        if "minimum" in schema and value < schema["minimum"]:
            _fail(errors, f"Too small: expected number to be >={schema['minimum']} at {_path(path)}")
        if "maximum" in schema and value > schema["maximum"]:
            _fail(errors, f"Too big: expected number to be <={schema['maximum']} at {_path(path)}")
        return value
    if expected == "boolean":
        if not isinstance(value, bool):
            _fail(errors, f"Invalid input: expected boolean, received {_received(value)} at {_path(path)}")
            return value
        return value
    return value


def validation_message(tool, errors):
    head = f"MCP error -32602: Input validation error: Invalid arguments for tool {tool}: {errors[0]}"
    if len(errors) == 1:
        return head
    return head + "\n" + "\n".join(errors[1:])
