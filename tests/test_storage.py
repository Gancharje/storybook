"""Private storage: a key is made by the server, and nothing leaves the root."""

import os
import stat
import uuid

import pytest

from travelbook.core import storage

OWNER = uuid.UUID("11111111-2222-4333-8444-555555555555")
OTHER = uuid.UUID("99999999-8888-4777-8666-555555555555")
STEM = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
CONTENT = b"the bytes of a private file"


@pytest.fixture
def local(tmp_path):
    root = tmp_path / "private"
    root.mkdir()
    return storage.LocalStorage(root)


def outside(tmp_path):
    """A directory next to the storage root: what a link must not lead to."""
    place = tmp_path / "outside"
    place.mkdir(exist_ok=True)
    return place


def make_link(target, link):
    try:
        os.symlink(os.fspath(target), os.fspath(link))
    except (NotImplementedError, OSError) as error:
        pytest.skip(f"symbolic links cannot be made here: {type(error).__name__}")


def test_a_key_has_the_form_trip_category_uuid_suffix():
    key = storage.new_key(OWNER, "original", "jpg")
    trip_id, category, stem, suffix = storage.parse_key(key)
    assert (trip_id, category, suffix) == (str(OWNER), "original", "jpg")
    uuid.UUID(stem)  # the name of the file is a UUID, chosen here
    assert key == f"{OWNER}/original/{stem}.jpg"


@pytest.mark.parametrize(
    ("category", "suffix"),
    [("original", "svg"), ("original", "html"), ("../../etc", "jpg"), ("photos", "jpg")],
)
def test_a_key_refuses_what_the_storage_never_holds(category, suffix):
    with pytest.raises(storage.InvalidKey):
        storage.new_key(OWNER, category, suffix)


def test_a_key_refuses_a_trip_id_that_is_not_a_uuid():
    with pytest.raises(storage.InvalidKey):
        storage.new_key("../../etc", "original", "jpg")


@pytest.mark.parametrize(
    "key",
    [
        "",
        "../etc/passwd",
        f"{OWNER}/original/../../etc/passwd",
        f"{OWNER}/original/{OWNER}",
        f"{OWNER}/original/{STEM}",
        f"{OWNER}/original/{STEM}.jpg/..",
        f"{OWNER}/original/{STEM}.svg",
        f"{OWNER}/../{OTHER}/original/{STEM}.jpg",
        f"{OWNER}/Original/{STEM}.jpg",
        f"{STEM.upper()}/original/{STEM}.jpg",  # a trip id in capitals is not a key
        f"{OWNER}\\original\\{STEM}.jpg",
        f"{OWNER}/original/{STEM}.JPG",
        f"{OWNER}/original/{STEM}.tar.gz",
        f"{OWNER}//{STEM}.jpg",
        f"{OWNER}/original/{STEM}.jpg\n",  # ``$`` alone would accept a final newline
        f"{OWNER}/original/{STEM}.jpg\r\n",
        f"\n{OWNER}/original/{STEM}.jpg",
        f" {OWNER}/original/{STEM}.jpg",
        None,
        42,
        b"bytes",
    ],
)
def test_no_other_shape_is_a_key(key):
    with pytest.raises(storage.InvalidKey):
        storage.parse_key(key)
    # Refused before anything is opened, whatever the operation is.
    with pytest.raises(storage.InvalidKey):
        storage.LocalStorage(".").exists(key)


def test_a_key_belongs_to_one_trip_only():
    key = storage.new_key(OWNER, "pdf", "pdf")
    assert storage.key_belongs_to(key, OWNER)
    assert storage.key_belongs_to(key, str(OWNER))
    assert not storage.key_belongs_to(key, OTHER)
    assert not storage.key_belongs_to("../../etc/passwd", OWNER)


def test_save_open_exists_delete(local):
    key = local.save(OWNER, "original", CONTENT, "jpg")
    assert local.exists(key) is True
    with local.open(key) as handle:
        assert handle.read() == CONTENT
    local.delete(key)
    assert local.exists(key) is False
    with pytest.raises(FileNotFoundError):
        local.open(key)
    local.delete(key)  # an absent file is no error


def test_two_saves_of_the_same_bytes_never_share_a_key(local):
    first = local.save(OWNER, "proxy", CONTENT, "png")
    second = local.save(OWNER, "proxy", CONTENT, "png")
    assert first != second
    assert local.exists(first) and local.exists(second)


# --- A key whose name is given, and the write that replaces under it -------------


def test_a_derived_key_has_the_form_of_the_storage_and_is_deterministic():
    key = storage.derived_key(OWNER, "derivative", STEM, "png")
    assert storage.parse_key(key) == (str(OWNER), "derivative", STEM, "png")
    assert key == f"{OWNER}/derivative/{STEM}.png"
    # The same inputs make the same key: writing again under it replaces.
    assert storage.derived_key(OWNER, "derivative", STEM, "png") == key
    assert storage.derived_key(OWNER, "derivative", uuid.UUID(STEM), "png") == key


def test_a_derived_key_belongs_to_its_trip_only():
    key = storage.derived_key(OWNER, "derivative", STEM, "png")
    assert storage.key_belongs_to(key, OWNER)
    assert not storage.key_belongs_to(key, OTHER)


@pytest.mark.parametrize(
    ("category", "suffix"),
    [("photos", "png"), ("original", "doc"), ("derivative", "svg"), ("derivative", "exe")],
)
def test_a_derived_key_refuses_what_the_storage_never_holds(category, suffix):
    with pytest.raises(storage.InvalidKey):
        storage.derived_key(OWNER, category, STEM, suffix)


@pytest.mark.parametrize("stem", ["not-a-uuid", "", "123", STEM + "-extra"])
def test_a_derived_key_refuses_a_stem_that_is_not_a_uuid(stem):
    with pytest.raises(storage.InvalidKey):
        storage.derived_key(OWNER, "derivative", stem, "png")


@pytest.mark.parametrize("owner", ["../../etc", "", None])
def test_a_derived_key_refuses_a_trip_id_that_is_not_a_uuid(owner):
    with pytest.raises(storage.InvalidKey):
        storage.derived_key(owner, "derivative", STEM, "png")


def test_save_as_writes_under_its_key_and_replaces_it_in_one_move(local):
    """A derived file is written again where it was: the same key reports the
    same file, the content is the last write, and nothing else lies around."""
    key = storage.derived_key(OWNER, "derivative", STEM, "png")
    assert local.save_as(key, b"first") == key
    assert local.save_as(key, b"second") == key
    with local.open(key) as handle:
        assert handle.read() == b"second"
    written = [
        path.relative_to(local.root).as_posix() for path in local.root.rglob("*") if path.is_file()
    ]
    assert written == [key]


@pytest.mark.parametrize("data", ["text", None, 42])
def test_only_bytes_are_saved_as(local, data):
    key = storage.derived_key(OWNER, "derivative", STEM, "png")
    with pytest.raises(TypeError):
        local.save_as(key, data)
    assert not local.exists(key)


def test_a_large_file_is_written_whole(local):
    data = bytes(range(256)) * 20000  # about 5 MB, more than any buffer
    key = local.save(OWNER, "pdf", data, "pdf")
    with local.open(key) as handle:
        assert handle.read() == data


@pytest.mark.parametrize("data", ["text", None, 42, [1, 2]])
def test_only_bytes_are_stored(local, data):
    with pytest.raises(TypeError):
        local.save(OWNER, "original", data, "jpg")


def test_a_bytearray_is_accepted(local):
    key = local.save(OWNER, "original", bytearray(CONTENT), "jpg")
    with local.open(key) as handle:
        assert handle.read() == CONTENT


def test_a_failed_write_leaves_nothing_behind(local, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(storage.os, "replace", refuse)
    with pytest.raises(OSError):
        local.save(OWNER, "original", CONTENT, "jpg")
    directory = local.root / str(OWNER) / "original"
    assert list(directory.iterdir()) == []
    assert list(local.root.iterdir()) == [local.root / str(OWNER)]


def test_the_root_is_created_by_the_first_save(tmp_path):
    root = tmp_path / "not-yet-there"
    made = storage.LocalStorage(root).save(OWNER, "derivative", CONTENT, "webp")
    assert root.is_dir() and made


def test_a_link_on_the_way_out_of_the_root_is_refused(local, tmp_path):
    elsewhere = outside(tmp_path)
    target = elsewhere / f"{STEM}.jpg"
    target.write_bytes(b"not for the application")
    # The trip's directory is a link to a place outside the storage.
    make_link(elsewhere, local.root / str(OWNER))
    for operation in (local.exists, local.open, local.delete):
        with pytest.raises(storage.InvalidKey):
            operation(f"{OWNER}/original/{STEM}.jpg")


def test_a_file_that_is_a_link_is_refused_even_inside_the_root(local, tmp_path):
    real = outside(tmp_path) / "real.jpg"
    real.write_bytes(CONTENT)
    directory = local.root / str(OWNER) / "original"
    directory.mkdir(parents=True)
    make_link(real, directory / f"{STEM}.jpg")
    with pytest.raises(storage.InvalidKey):
        local.open(f"{OWNER}/original/{STEM}.jpg")


def test_the_root_itself_may_be_reached_through_a_link(local, tmp_path):
    """A mounted volume is often a link; what must stay inside is the file."""
    real_root = outside(tmp_path) / "volume"
    real_root.mkdir()
    link = tmp_path / "private-link"
    make_link(real_root, link)
    through = storage.LocalStorage(link)
    key = through.save(OWNER, "original", CONTENT, "jpg")
    assert through.exists(key)
    assert (real_root / key).is_file()
    assert (real_root / key).read_bytes() == CONTENT


def test_the_content_type_comes_from_the_suffix():
    assert storage.content_type("jpg") == "image/jpeg"
    assert storage.content_type("jpeg") == "image/jpeg"
    assert storage.content_type("png") == "image/png"
    assert storage.content_type("webp") == "image/webp"
    assert storage.content_type("pdf") == "application/pdf"
    assert set(storage.SUFFIX_TYPES) == {"jpg", "jpeg", "png", "webp", "pdf", "svg"}
    assert storage.content_type("svg") == "image/svg+xml"
    with pytest.raises(KeyError):
        storage.content_type("docx")
    # SVG keys are accepted in the art category alone (PR-21): the photo and
    # document categories keep refusing it.
    assert not storage._allowed_suffix("photo", "svg")
    assert not storage._allowed_suffix("document", "svg")
    assert storage._allowed_suffix("art", "svg")


@pytest.mark.skipif(os.name != "posix", reason="file modes are a POSIX property")
def test_directories_and_files_are_readable_by_the_owner_only(tmp_path):
    made = storage.LocalStorage(tmp_path / "fresh").save(OWNER, "original", CONTENT, "jpg")
    stored = tmp_path / "fresh" / made
    assert stat.S_IMODE((tmp_path / "fresh").stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "fresh" / str(OWNER)).stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "fresh" / str(OWNER) / "original").stat().st_mode) == 0o700
    assert stat.S_IMODE(stored.stat().st_mode) == 0o600
