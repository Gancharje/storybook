"""Project a confirmed oriented box through the exact displayed transformation."""

from fractions import Fraction

from travelbook.artwork import photos
from travelbook.artwork.graphics import identity, svg
from travelbook.core.errors import ApiError


def _rect(value):
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 4
        or any(type(n) is not int for n in value)
        or not 0 <= value[0] < value[2]
        or not 0 <= value[1] < value[3]
    ):
        raise svg.GraphicUnavailable("Invalid displayed rectangle.")
    return tuple(value)


def _contains(outer, inner):
    return (
        outer[0] <= inner[0] <= inner[2] <= outer[2]
        and outer[1] <= inner[1] <= inner[3] <= outer[3]
    )


def _map(box, source, destination):
    return tuple(
        destination[i % 2]
        + Fraction(box[i] - source[i % 2], source[i % 2 + 2] - source[i % 2])
        * (destination[i % 2 + 2] - destination[i % 2])
        for i in range(4)
    )


def project(anchor, *, width, height):
    geometry = identity.geometry(width, height)
    w, h = geometry["width_um"], geometry["height_um"]
    try:
        box = photos.pixel_box(tuple(anchor["bbox"]), tuple(anchor["source_dimensions"]))
        source = _rect(anchor["source_rectangle"])
        destination = _rect(anchor["destination_rectangle"])
        output = _rect([0, 0, *anchor["output_dimensions"]])
        rect = _rect(anchor["rect_um"])
        clip = _rect(anchor["clip_um"])
        if (
            not _contains([0, 0, *anchor["source_dimensions"]], source)
            or not _contains(source, box)
            or not _contains(output, destination)
            or not _contains([0, 0, w, h - 12000], rect)
            or not _contains(rect, clip)
            or (rect[2] - rect[0]) * output[3] != (rect[3] - rect[1]) * output[2]
        ):
            raise svg.GraphicUnavailable("Unsafe displayed anchor placement.")
        mapped = _map(_map(box, source, destination), output, rect)
        if not _contains(clip, mapped):
            raise svg.GraphicUnavailable("Displayed anchor is clipped.")
        return [round((mapped[i] + mapped[i + 2]) / 2) for i in (0, 1)]
    except (ApiError, KeyError, TypeError, ZeroDivisionError) as error:
        raise svg.GraphicUnavailable("Displayed anchor unavailable.") from error
