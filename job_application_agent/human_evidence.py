"""Explicit local answers scoped to the current form snapshot."""
from collections import Counter
from job_application_agent.discovered_planning import Mapping


def resolve_required(schema, permitted, *, ask=input, show=print, confirmed=None, evidence_tools=None, observe=None):
    result = dict(permitted)
    labels = Counter(f.label.casefold().strip() for f in schema.fields)
    for field in schema.fields:
        if not field.required or field.id in result:
            continue
        if (field.disabled or not field.locator or field.locator.matches != 1
                or not field.label.strip() or labels[field.label.casefold().strip()] != 1):
            if observe is not None:
                observe(field.id, "ineligible")
            continue
        if field.kind not in {"text", "textarea", "email", "url", "tel", "select", "aria_listbox", "checkbox"}:
            if observe is not None:
                observe(field.id, "ineligible")
            continue
        options = []
        if field.kind in {"select", "aria_listbox"}:
            if field.options_truncated:
                if observe is not None:
                    observe(field.id, "ineligible")
                continue
            counts = Counter(o.label for o in field.options)
            options = [o.label for o in field.options if not o.disabled and counts[o.label] == 1 and o.label.strip()]
            if not options:
                if observe is not None:
                    observe(field.id, "ineligible")
                continue
        elif field.kind == "checkbox":
            options = ["true", "false"]
        # repr prevents terminal control sequences in untrusted DOM labels.
        show("Unresolved required field: " + repr(field.label))
        if options:
            show("Allowed answers: " + repr(options))
        if evidence_tools is not None and len(field.label) <= 500:
            suggestions = evidence_tools.call("search_semantic_evidence", {"query": field.label})
            if any(suggestions.values()):
                show("Local evidence suggestions (not equivalent answers; verify relevance and currency):")
                show(repr(suggestions))
        value = ask("Enter answer (blank to skip): ").strip()
        if not value:
            if observe is not None:
                observe(field.id, "skipped")
            continue
        if len(value) > 4000 or (options and value not in options):
            if observe is not None:
                observe(field.id, "invalid")
            continue
        action = {"select": "select", "aria_listbox": "aria_select", "checkbox": "check"}.get(field.kind, "fill")
        result[field.id] = Mapping(action, "configured_answer", value)
        if observe is not None:
            observe(field.id, "supplied", action)
        if confirmed is not None:
            confirmed[field.label] = value
    return result
