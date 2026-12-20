"""Model-driven read-only tool loop with no applicant values in observations."""
import json
from job_application_agent.managed import ManagedError


def run_planning_loop(schema, mappings, turn, *, max_turns=4):
    if not 1 <= max_turns <= 8:
        raise ValueError("Expected 1–8 planning turns.")
    fields = {field.id: field for field in schema.fields}
    observations = []
    for _ in range(max_turns):
        output = turn(list(observations))
        try:
            if not isinstance(output, str) or len(output) > 100_000:
                raise ValueError
            obj = json.loads(output)
            if not isinstance(obj, dict):
                raise ValueError
            if set(obj) == {"actions"}:
                return output
            if set(obj) != {"tool", "field"} or obj["tool"] != "inspect_mapping":
                raise ValueError
            field = obj["field"]
            if not isinstance(field, str) or field not in fields:
                raise ValueError
            mapping = mappings.get(field)
            observations.append({"field": field, "required": fields[field].required,
                                 "allowed": {"action": mapping.action,
                                             "profile_key": mapping.profile_key}
                                 if mapping else None})
        except (ValueError, TypeError, KeyError):
            raise ManagedError("Invalid planning tool request.") from None
    raise ManagedError("Planning turn budget exhausted; no plan approved.")
