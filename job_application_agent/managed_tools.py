"""Native Agents API function tools; only opaque mapping metadata leaves local memory."""
import json
from job_application_agent.managed import ManagedError

INSPECT_MAPPING = {
    "type": "function", "name": "inspect_mapping",
    "description": "Inspect the permitted action reference for an observed field.",
    "parameters": {"type": "object", "properties": {"field": {"type": "string"}},
                   "required": ["field"], "additionalProperties": False},
}


def mapping_handler(schema, mappings):
    fields = {field.id: field for field in schema.fields}

    def handle(name, arguments):
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                raise ManagedError("Invalid function arguments.") from None
        if (name != "inspect_mapping" or not isinstance(arguments, dict)
                or set(arguments) != {"field"} or not isinstance(arguments["field"], str)
                or arguments["field"] not in fields):
            raise ManagedError("Invalid mapping function request.")
        field = arguments["field"]
        mapping = mappings.get(field)
        return {"field": field, "required": fields[field].required,
                "allowed": {"action": mapping.action, "profile_key": mapping.profile_key}
                if mapping else None}
    return handle
