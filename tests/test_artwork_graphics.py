"""Local SVG production pins; no external assets, provider or download."""

from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from travelbook.artwork.graphics import identity, ratings, svg, typography
from travelbook.core import fonts, storage
from travelbook.trips import services

NS = "http://www.w3.org/2000/svg"


def document(body):
    return (
        f'<svg xmlns="{NS}" width="100mm" height="40mm" viewBox="0 0 100 40">{body}</svg>'.encode()
    )


@pytest.mark.parametrize(
    "body",
    [
        "<script/>",
        "<foreignObject/>",
        "<image href='https://example.invalid/x'/>",
        "<style>rect{fill:red}</style>",
        "<rect x='1' y='1' width='2' height='2' onclick='x'/>",
        "<rect x='1' y='1' width='2' height='2' style='fill:red'/>",
        "<rect x='1' y='1' width='2' height='2' fill='url(https://example.invalid/x)'/>",
        "<rect xmlns='urn:foreign'/>",
        "<g xmlns:x='urn:foreign'/>",
        "<rect x='NaN' y='1' width='2' height='2'/>",
        "<path d='M 0 0 A 1 1 0 0 0 2 2'/>",
        "<?other value?>",
        "<!-- comment -->",
        "<text x='1' y='2' font-family='Arial' font-size='3'>x</text>",
    ],
)
def test_svg_refuses_unsafe_xml(body):
    with pytest.raises(svg.GraphicUnavailable):
        svg.validate(document(body))


@pytest.mark.parametrize(
    "prefix",
    [
        b"<!DOCTYPE svg>",
        b'<!DOCTYPE svg [<!ENTITY x "x">]>',
        b'<?xml version="1.0"?>',
        b'<?xml-stylesheet href="x"?>',
    ],
)
def test_svg_refuses_declarations(prefix):
    with pytest.raises(svg.GraphicUnavailable):
        svg.validate(prefix + document(""))


@pytest.mark.parametrize(
    "body",
    [
        "<g>" * 17 + "</g>" * 17,
        "<g/>" * 1024,
        "<text x='1' y='2' font-family='Lato' font-size='3'>" + "x" * 8193 + "</text>",
        "<path d='" + "M 0 0 " * 1500 + "'/>",
        "<rect x='1' y='1' width='2' height='2' clip-path='url(#missing)'/>",
    ],
)
def test_svg_bounds_and_dangling_clip(body):
    with pytest.raises(svg.GraphicUnavailable):
        svg.validate(document(body))


def test_svg_size_limit():
    with pytest.raises(svg.GraphicUnavailable):
        svg.validate(document(" " * (256 * 1024)))


@pytest.mark.parametrize("category", sorted(storage.CATEGORIES - {"art"}))
def test_svg_art_only(category):
    trip, stem = uuid4(), uuid4()
    with pytest.raises(storage.InvalidKey):
        storage.new_key(trip, category, "svg")
    with pytest.raises(storage.InvalidKey):
        storage.derived_key(trip, category, stem, "svg")
    with pytest.raises(storage.InvalidKey):
        storage.parse_key(f"{trip}/{category}/{stem}.svg")
    with pytest.raises(storage.InvalidKey):
        storage.key_syntax(category, "svg")
    assert "svg" not in storage.key_syntax(category)


@pytest.mark.django_db
def test_svg_private_attachment(private_media):
    user = get_user_model().objects.create_user("svg-owner")
    other = get_user_model().objects.create_user("svg-other")
    trip = services.create_trip(user, language="en", consent=True)
    data = document("<rect x='1' y='1' width='2' height='2'/>")
    key = storage.LocalStorage(private_media).save(trip.pk, "art", data, "svg")
    assert storage.parse_key(key)[-1] == "svg"
    url = f"/trips/{trip.pk}/files/{key}"
    client = Client()
    client.force_login(user)
    response = client.get(url)
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == data
    assert response["Content-Type"] == "image/svg+xml"
    assert response["Content-Disposition"].startswith("attachment;")
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Cache-Control"] == "private, no-store"
    client.force_login(other)
    assert client.get(url).status_code == 404
    assert Client().get(url).status_code == 404


def test_font_missing_or_substituted(tmp_path, monkeypatch):
    original = fonts.settings.TRAVELBOOK_FONT_ROOT / "noto/NotoSerif-Regular.ttf"
    substitute = original.read_bytes()
    monkeypatch.setattr(fonts.settings, "TRAVELBOOK_FONT_ROOT", tmp_path)
    with pytest.raises(svg.GraphicUnavailable):
        typography.face("Lato")
    path = tmp_path / "lato/Lato-Regular.ttf"
    path.parent.mkdir()
    path.write_bytes(substitute)
    assert fonts.pinned_face("lato/Lato-Regular.ttf", 20) is None
    with pytest.raises(svg.GraphicUnavailable):
        typography.face("Lato")


@pytest.mark.parametrize("family", ["Lato", "Noto Serif"])
def test_glyphs_overflow_and_rendered_fidelity(family):
    face = typography.face(family)
    assert len(face.digest) == 64
    with pytest.raises(svg.GraphicUnavailable):
        typography.measure(face, "A very long line", 4, 1)
    with pytest.raises(svg.GraphicUnavailable):
        typography.measure(face, "\U0010ffff", 4, 100)
    root = svg.canvas(100, 40)
    typography.line(root, face, "Latin — Кириллица & < >", 5, 15, 4, 90)
    data = svg.encode(root)
    assert b"&amp;" in data and b"&lt;" in data
    assert typography.proof(data, {"font_hashes": {family: face.digest}})


def test_rating_never_infers_numbers():
    payload = {
        "label": "Good",
        "numeric_value": 8,
        "scale_min": 0,
        "scale_max": 10,
        "unit": "points",
    }
    result = ratings.render("I01", payload, predicate="rating", value="Good", confirmed=True)
    assert result.data is None and result.fallback == "T05"


def test_exact_rating_scale_and_changed_input():
    payload = {
        "label": "Rating",
        "numeric_value": 4,
        "scale_min": 1,
        "scale_max": 5,
        "unit": "points",
    }
    result = ratings.render("I01", payload, predicate="rating", value=4, confirmed=True)
    assert result.data and b"4" in result.data and b"points" in result.data
    assert result == ratings.render("I01", payload, predicate="rating", value=4, confirmed=True)
    changed = ratings.render(
        "I01", payload | {"numeric_value": 3}, predicate="rating", value=3, confirmed=True
    )
    assert changed.data != result.data
    assert changed.manifest["output_hash"] != result.manifest["output_hash"]


def test_sensory_known_and_unknown():
    payload = {"icon_key": "spicy", "label": "Some dishes too spicy"}
    result = ratings.render(
        "I02", payload, predicate="sensory", value="some_dishes_too_spicy", confirmed=True
    )
    assert result.data and b"<path" in result.data
    assert (
        ratings.render(
            "I02",
            payload | {"icon_key": "unknown"},
            predicate="sensory",
            value="some_dishes_too_spicy",
            confirmed=True,
        ).fallback
        == "text"
    )


def test_favorite_requires_explicit_preference():
    payload = {"label": "Favorite"}
    for value, confirmed in [(False, True), (True, False), ("chosen_photo", True)]:
        result = ratings.render(
            "I03", payload, predicate="favorite", value=value, confirmed=confirmed
        )
        assert result.data is None and result.fallback == "omit"
    result = ratings.render("I03", payload, predicate="favorite", value=True, confirmed=True)
    assert result.data and b"<path" in result.data


def test_svg_aggregate_path_bound():
    path = "M 0 0 " + "L 1 1 " * 1023
    assert len(path) < svg.MAX_ATTRIBUTE_LENGTH
    element = f"<path d='{path}'/>"
    assert svg.validate(document(element * 4)) == (100, 40)
    with pytest.raises(svg.GraphicUnavailable):
        svg.validate(document(element * 4 + "<path d='M 0 0'/>"))


@pytest.mark.parametrize("shift", ["run", "group"])
def test_converted_text_displacement_is_refused(monkeypatch, shift):
    font = typography.face("Lato")
    root = svg.canvas(100, 40)
    typography.line(root, font, "Latin — Кириллица", 5, 15, 4, 90)
    data = svg.encode(root)
    manifest = {"font_hashes": {"Lato": font.digest}}
    assert typography.proof(data, manifest)
    convert = typography.svg2rlg

    def displaced(*args, **kwargs):
        drawing = convert(*args, **kwargs)
        if shift == "run":
            next(typography._strings(drawing)).x += 10
        else:
            drawing.translate(10, 0)
        return drawing

    monkeypatch.setattr(typography, "svg2rlg", displaced)
    with pytest.raises(svg.GraphicUnavailable, match="geometry"):
        typography.proof(data, manifest)


def test_effective_identity_changes_and_refuses_reuse(monkeypatch):
    payload = {
        "label": "Good",
        "numeric_value": None,
        "scale_min": None,
        "scale_max": None,
        "unit": None,
    }
    evidence = {"claim:synthetic": "a" * 64}

    def render(**changes):
        args = {
            "predicate": "rating",
            "value": "Good",
            "confirmed": True,
            "evidence_hashes": evidence,
        } | changes
        return ratings.render("I01", payload, **args)

    original = render()
    assert original.manifest["geometry"]["width_um"] == 100000
    assert original.manifest["library_versions"]
    assert original.manifest["evidence_hashes"] == evidence
    assert identity.matches(original.manifest, render(width=100.0).manifest)
    for changed in (render(width=101), render(evidence_hashes={"claim:synthetic": "b" * 64})):
        assert changed.manifest["configuration_hash"] != original.manifest["configuration_hash"]
        assert not identity.matches(original.manifest, changed.manifest)
    versions = identity.library_versions()
    monkeypatch.setattr(identity, "library_versions", lambda: versions | {"svglib": "changed"})
    changed = render()
    assert changed.data == original.data
    assert changed.manifest["configuration_hash"] != original.manifest["configuration_hash"]
    assert not identity.matches(original.manifest, changed.manifest)


@pytest.mark.parametrize("fill", ["#ffffff", "#243238", "#a95e48"])
def test_partial_text_occlusion_is_refused(fill):
    font = typography.face("Lato")
    root = svg.canvas(100, 40)
    typography.line(root, font, "Latin and Cyrillic — Кириллица", 5, 15, 4, 90)
    manifest = {"font_hashes": {"Lato": font.digest}}
    assert typography.proof(svg.encode(root), manifest)
    # Cover the upper half of the first few glyphs, leaving the rest visible.
    # The PDF's text objects and extraction still contain the entire string.
    svg.child(root, "rect", x="5", y="11", width="10", height="3", fill=fill)
    with pytest.raises(svg.GraphicUnavailable, match="occlu"):
        typography.proof(svg.encode(root), manifest)


def test_nonoverlapping_shape_preserves_text_visibility():
    font = typography.face("Lato")
    root = svg.canvas(100, 40)
    typography.line(root, font, "Latin — Кириллица", 5, 15, 4, 90)
    svg.child(root, "rect", x="5", y="20", width="10", height="3", fill="#243238")
    assert typography.proof(svg.encode(root), {"font_hashes": {"Lato": font.digest}})
