"""Synthetic coordinate QA; no real photos or provider requests."""

import io
import json

import pytest
from PIL import Image

from tests.handoff import example
from tools.bbox_overlay import main, render


def proxy():
    data = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(data, format="PNG")
    return data.getvalue()


def test_overlay_coordinates_and_missing_box():
    response = example("l1")
    image = render(proxy(), response)
    assert image.size == (40, 30)
    assert image.getpixel((8, 7)) == (220, 40, 40)
    assert image.getpixel((27, 23)) == (220, 40, 40)
    assert image.getpixel((39, 29)) == (255, 255, 255)
    response["objects"][0]["bbox_xyxy"] = None
    unlocated = render(proxy(), response)
    assert unlocated.getpixel((8, 7)) == (255, 255, 255)
    response["objects"][0]["bbox_xyxy"] = [0.9, 0.1, 0.1, 0.8]
    with pytest.raises(ValueError):
        render(proxy(), response)


def test_cli_preserves_proxy_and_does_not_overwrite(tmp_path):
    image = tmp_path / "synthetic.png"
    analysis = tmp_path / "l1.json"
    output = tmp_path / "qa.png"
    image.write_bytes(proxy())
    analysis.write_text(json.dumps(example("l1")), encoding="utf-8")
    args = ["--proxy", str(image), "--analysis", str(analysis), "--output", str(output)]
    assert main(args) == 0
    assert image.read_bytes() == proxy()
    with Image.open(output) as result:
        assert result.size == (40, 30)
        assert not result.getexif()
    with pytest.raises(SystemExit) as failure:
        main(args)
    assert failure.value.code == 2
