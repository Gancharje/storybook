"""Reading a drawing back in the tests, the one strict way.

The drawings are made by this project, and the tests read them back to
assert on them. They are read here, never through
``xml.etree.ElementTree.fromstring``: an ``xml.parsers.expat`` parser
refuses a document type declaration and every entity declaration before it
hands out anything, so a document that carries a DTD -- and with it the
entity-expansion attacks a DTD makes possible -- never reaches an
assertion, and an entity the document uses but never declares is an error
of the parser, not a substitution. What comes through is an ordinary
``xml.etree.ElementTree`` element tree, built by ``TreeBuilder`` with the
namespaces expanded exactly as ``ElementTree`` expands them, so the
assertions read ``{namespace}tag`` as they always did.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
import xml.parsers.expat as expat


class Refused(ValueError):
    """The document declares a DTD or an entity; the tests read none."""


def _expanded(name: str, scope: dict[str, str]) -> str:
    """The ``ElementTree`` spelling of an element name in one scope. A
    default namespace applies to element names; it never applies to
    attribute names (an unprefixed attribute is in no namespace)."""
    if ":" in name:
        prefix, local = name.split(":", 1)
        uri = scope.get(prefix)
        if uri is None:
            raise expat.ExpatError(f"the prefix {prefix!r} of {name!r} is not declared")
        return f"{{{uri}}}{local}"
    uri = scope.get("")
    return f"{{{uri}}}{name}" if uri else name


def parse(text: str) -> ET.Element:
    """The root element of a drawing, read strictly."""
    parser = expat.ParserCreate()
    builder = ET.TreeBuilder()
    scopes: list[dict[str, str]] = [{}]

    def start(raw_name: str, raw_attrs: dict[str, str]) -> None:
        scope = dict(scopes[-1])
        for key, value in raw_attrs.items():
            if key == "xmlns":
                scope[""] = value
            elif key.startswith("xmlns:"):
                scope[key[len("xmlns:") :]] = value
        scopes.append(scope)
        attrs = {}
        for key, value in raw_attrs.items():
            if key == "xmlns" or key.startswith("xmlns:"):
                continue
            if ":" in key:
                attrs[_expanded(key, scope)] = value
            else:
                attrs[key] = value
        builder.start(_expanded(raw_name, scope), attrs)

    def end(raw_name: str) -> None:
        builder.end(_expanded(raw_name, scopes.pop()))

    def characters(data: str) -> None:
        if data:
            builder.data(data)

    def doctype(*_args: object) -> None:
        raise Refused("the document declares a document type")

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.StartDoctypeDeclHandler = doctype
    # No EntityDeclHandler here: an entity can only be declared inside a
    # DTD, and the document type declaration above is refused before any of
    # it is read.
    parser.buffer_text = True
    parser.Parse(text.encode("utf-8"), True)
    return builder.close()


__all__ = ["Refused", "parse"]
