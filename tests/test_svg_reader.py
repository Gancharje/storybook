"""The strict reader of the tests: what it refuses, and what it reads.

Every drawing of this package is read back through ``tests.svg.parse``,
which hands out elements only after refusing a document type declaration
and every entity declaration (the commit gate names XML entity expansion).
"""

import xml.parsers.expat as expat

import pytest

from tests import svg


def _drawing() -> str:
    from travelbook.artwork.decor import decor, placement
    from travelbook.artwork.graphics.base import Slot

    slot = Slot(60.0, 40.0)
    item = decor("D06")
    return placement(item, slot, item.z_order, None).svg


def test_it_reads_a_drawing_of_this_package():
    root = svg.parse(_drawing())
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    texts = list(root.iter("{http://www.w3.org/2000/svg}text"))
    assert texts == []  # a decoration draws no text


def test_it_refuses_a_document_with_a_doctype():
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<!DOCTYPE svg [<!ELEMENT svg ANY>]>"
        '<svg xmlns="http://www.w3.org/2000/svg"/>'
    )
    with pytest.raises(svg.Refused):
        svg.parse(document)


def test_it_refuses_a_document_with_an_entity_declaration():
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<!DOCTYPE svg [<!ENTITY wide "aacaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa">]>'
        '<svg xmlns="http://www.w3.org/2000/svg"><text>&wide;</text></svg>'
    )
    with pytest.raises(svg.Refused):
        svg.parse(document)


def test_an_entity_the_document_never_declares_is_a_parser_error():
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<svg xmlns="http://www.w3.org/2000/svg"><text>&laugh;</text></svg>'
    )
    with pytest.raises(expat.ExpatError):
        svg.parse(document)


def test_a_prefix_that_is_not_declared_is_a_parse_error_not_a_tag():
    document = "<svg><xlink:href/></svg>"
    with pytest.raises(expat.ExpatError):
        svg.parse(document)


def test_a_doctype_is_refused_before_any_of_it_is_read():
    # A DTD full of entity declarations never gets as far as the entities:
    # the document type declaration itself is refused.
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<!DOCTYPE svg [<!ENTITY a short><!ENTITY b &a;&a;><!ENTITY c &b;&b;>]>"
        '<svg xmlns="http://www.w3.org/2000/svg"><text>&c;</text></svg>'
    )
    with pytest.raises(svg.Refused):
        svg.parse(document)
