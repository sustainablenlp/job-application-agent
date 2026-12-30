"""Native Agents API function tools; only opaque mapping metadata leaves local memory."""
import json
from job_application_agent.managed import ManagedError

from job_application_agent.tools import INSPECT_MAPPING, TOOL_REGISTRY


def mapping_handler(schema, mappings):
    spec = TOOL_REGISTRY["inspect_mapping"]

    def handle(name, arguments):
        if name != spec.name:
            raise ManagedError("Invalid mapping function request.")
        if isinstance(arguments, str):
            try:
                def unique(pairs):
                    result = {}
                    for key, value in pairs:
                        if key in result:
                            raise ValueError
                        result[key] = value
                    return result
                arguments = json.loads(arguments, object_pairs_hook=unique)
            except (ValueError, RecursionError):
                raise ManagedError("Invalid function arguments.") from None
        try:
            output = spec.invoke(arguments, context={"schema": schema, "permitted": mappings})
            return output.model_dump(mode="json")
        except ValueError:
            raise ManagedError("Invalid mapping function request.") from None
    return handle
