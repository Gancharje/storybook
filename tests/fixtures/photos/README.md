# Synthetic pictures

Every file here is drawn by `tests/tools/make_photos.py` with Pillow. None is a
photograph, a scan or anybody's data: they are gradients, blocks and shapes.
`manifest.json` holds the SHA-256 of each file, and a test fails when a file
differs from what the script draws.

To draw them again: `python -m tests.tools.make_photos`
