"""The reachability report of the fixed template library: one line per
component type, the pages and slots that take it, and the gate a choice
must pass.

Derived from the library and the catalogue at run time, never typed by
hand: for every type, the slots whose ``accepted_pairs`` name it, and --
where the catalogue makes the type optional or generated -- the declared
variants that omit it (the gate: the sibling choice exists, so the plan may
go without the type when its provider cannot make it). The eight
template-owned decorations are reported as the drawings the templates own;
their kind vocabulary and placements are authored in PR-26. This is a
development report for the evidence and the reviewers; the matcher that
really plans these pages is PR-26/PR-27.

Run from the root of the working copy:

    python -m tests.tools.coverage_report
"""

import os


def lines() -> list[str]:
    """One line per component type, sorted: id, the production the catalogue
    declares, the pages and slots that take it, the gate."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "travelbook.settings.test")
    import django
    from django.apps import apps

    if not apps.ready:
        django.setup()
    from travelbook.catalog import rules as catalog_rules
    from travelbook.publishing import library

    templates = library.templates()
    report = []
    for component_type in sorted(catalog_rules.rules()):
        rule = catalog_rules.rules()[component_type]
        holders = []
        for template in templates.values():
            for page in template.pages:
                for slot in page.slots:
                    if slot.takes_type(component_type):
                        holders.append(f"{template.id}.{slot.id}")
        gate = ""
        if not holders:
            gate = (
                "template-owned decoration; placement authored in PR-26"
                if rule.production == "template"
                else "NO SLOT"
            )
        elif rule.optional or rule.production in ("cutout", "generated", "montage"):
            gates = []
            seen_templates = []
            for holder in holders:
                template_id = holder.split(".")[0]
                if template_id in seen_templates:
                    continue
                seen_templates.append(template_id)
                template = templates[template_id]
                if not template.variants:
                    continue
                free = [
                    variant.id
                    for variant in template.variants
                    if not any(
                        slot.takes_type(component_type)
                        for page in template.pages
                        for slot in template.variant_slots(variant.id, page=page.index)
                    )
                ]
                if free:
                    gates.append(f"{template_id} omits in {','.join(free)}")
            gate = "; ".join(gates) if gates else "no variant gate"
        slots_text = " ".join(holders) if holders else "-"
        report.append(f"{component_type} | {rule.production} | {slots_text} | {gate}")
    return report


def main() -> int:
    for line in lines():
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
