"""The page of a trip and its photos: the form that adds them without a script,
the form under each photo that removes it, and who may see any of it.

The clients here enforce the CSRF check; a token is read from the form of the
page, as a browser sends it, and so is the key of the form — made when the page
is drawn, so that a form sent twice is one request. What is decided is the
service's (``tests/test_assets_services.py``); here it is what the page shows
for it. Every picture is drawn by ``tests/tools/make_photos.py``.
"""

import io
import re
import uuid
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import Client
from django.urls import reverse
from PIL import Image

from tests.tools import make_photos as m
from travelbook.trips import images, services
from travelbook.trips.models import Asset
from travelbook.web import trips as pages

pytestmark = pytest.mark.django_db

PHRASE = "a passphrase chosen for a test account"
User = get_user_model()
UPLOAD_FORM = re.compile(
    r'<form method="post" action="[^"]+" enctype="multipart/form-data".*?</form>', re.S
)
PHOTO_FORMS = re.compile(
    r'<form method="post" action="([^"]+)" class="photo-remove".*?</form>', re.S
)
HIDDEN = re.compile(r'<input type="hidden" name="([^"]+)" value="([^"]*)">')
COUNT = re.compile(r'<p class="meta" data-count>([^<]*)</p>')
LISTED = re.compile(r'<span class="meta photo-name">([^<]+)</span>')
SOURCE = re.compile(r'<img src="([^"]+)"')
NOTICE = re.compile(r'<p class="errors" role="alert">([^<]*)</p>')


class Sent(io.BytesIO):
    """A file as a browser sends it from the form: bytes with a name."""

    def __init__(self, name, data):
        super().__init__(data)
        self.name = name


def file(name, data=None) -> Sent:
    return Sent(name, m.fixture(name) if data is None else data)


def page(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def shown(client, trip) -> str:
    """The page of the trip as its owner's browser gets it."""
    response = client.get(reverse("trip", args=[trip.id]))
    assert response.status_code == 200, response.status_code
    return response.content.decode("utf-8")


def hidden_of(form: str) -> dict:
    return dict(HIDDEN.findall(form))


def upload_form(text: str) -> tuple[str, dict]:
    """The form that adds photos: where it goes, and what it carries hidden."""
    (form,) = UPLOAD_FORM.findall(text)
    action = re.search(r'action="([^"]+)"', form).group(1)
    return action, hidden_of(form)


def remove_forms(text: str) -> list[tuple[str, dict]]:
    """The form under each photo, in the order the photos are shown."""
    return [(found.group(1), hidden_of(found.group(0))) for found in PHOTO_FORMS.finditer(text)]


def stored_files(root) -> list:
    return [path for path in root.rglob("*") if path.is_file()]


def added_by_the_service(user, trip, *names) -> list[dict]:
    """Photos put in the trip behind the page, for a test about another
    request."""
    answer = services.add_assets(
        user, trip.id, [file(name) for name in names], idempotency_key=str(uuid.uuid4())
    )
    assert answer.status == 201
    return answer.body["accepted"]


# --- What the page shows -------------------------------------------------------------


def test_the_page_shows_the_form_its_key_the_limits_and_the_notice(trip):
    maria = trip.owner
    client = page(maria)
    first = shown(client, trip)
    second = shown(client, trip)
    # The page shows a person's photos and carries the keys of its forms.
    assert "no-store" in client.get(reverse("trip", args=[trip.id]))["Cache-Control"]
    (form,) = UPLOAD_FORM.findall(first)
    assert f'data-api="{reverse("api_assets", args=[trip.id])}"' in form
    assert 'data-revision="1"' in form and 'data-max-bytes="20971520"' in form
    assert 'name="files" accept="image/jpeg,image/png,image/webp" multiple required' in form
    assert "JPEG, PNG or WebP, up to 20 MiB each" in form
    assert "batches of at most 10" in form
    # The consent the person agreed to when the trip was made is said again
    # where the photos go.
    assert "sent to the configured AI provider" in form and "metadata are removed" in form
    assert "Add only photos you have the right to use" in form
    assert COUNT.search(first).group(1) == "0 of 200 photos"
    assert "No photos yet." in first
    assert remove_forms(first) == []
    # The key is made when the page is drawn: two pages carry two keys, and
    # each names the revision its form is made for.
    keys = [upload_form(text)[1] for text in (first, second)]
    assert [fields["expected_revision"] for fields in keys] == ["1", "1"]
    assert keys[0]["idempotency_key"] != keys[1]["idempotency_key"]
    for fields in keys:
        uuid.UUID(fields["idempotency_key"])
    assert set(fields) == {"csrfmiddlewaretoken", "idempotency_key", "expected_revision"}


def test_the_script_and_the_stylesheet_are_found_and_agree_with_the_api(trip):
    script, stylesheet = finders.find("web/photos.js"), finders.find("web/photos.css")
    assert script and stylesheet
    text = Path(script).read_text(encoding="utf-8")
    # What the script sends is what the two routes of the photos ask for.
    for needed in ('"Idempotency-Key"', '"X-CSRFToken"', '"Expected-Revision"'):
        assert needed in text
    assert 'body.append("expected_revision", revision)' in text
    # The addresses the script sends to are the addresses of the page (the
    # form carries the one of the API), and the one it builds for the form of a
    # photo it added is the address the page would have drawn.
    assert "form.dataset.api" in text
    photo = uuid.uuid4()
    built = f"{reverse('trip', args=[trip.id])}assets/{photo}/remove/"
    assert built == reverse("trip_asset_remove", args=[trip.id, photo])


def test_the_photos_are_shown_with_their_names_their_sizes_and_a_thumbnail(trip):
    maria = trip.owner
    added_by_the_service(maria, trip, "landscape.jpg", "rotated.jpg", "tiny.png")
    text = shown(page(maria), trip)
    assert LISTED.findall(text) == [
        "landscape.jpg · 960×640",
        "rotated.jpg · 640×960",
        "tiny.png · 1×1",
    ]
    assert COUNT.search(text).group(1) == "3 of 200 photos"
    assert "No photos yet." not in text
    sources = SOURCE.findall(text)
    assert len(sources) == 3
    for source, photo in zip(sources, services.assets_ready(trip), strict=True):
        assert source == reverse("trip_file", args=[trip.id, photo.thumbnail_key])
    assert "<dt>Revision</dt><dd>2</dd>" in text
    forms = remove_forms(text)
    assert [action for action, _fields in forms] == [
        reverse("trip_asset_remove", args=[trip.id, photo.id])
        for photo in services.assets_ready(trip)
    ]
    # The key of a removal is the key of the page and the photo, and it names
    # the revision the page shows.
    page_key = upload_form(text)[1]["idempotency_key"]
    for fields, photo in zip(
        [fields for _action, fields in forms], services.assets_ready(trip), strict=True
    ):
        assert fields["idempotency_key"] == f"{page_key}:{photo.id}"
        assert fields["expected_revision"] == "2"


def test_the_thumbnail_the_page_shows_comes_through_the_owners_route_alone(trip):
    maria = trip.owner
    peter = User.objects.create_user("peter", password=PHRASE)
    added_by_the_service(maria, trip, "landscape.jpg", "rotated.jpg")
    client = page(maria)
    sources = SOURCE.findall(shown(client, trip))
    for source, size in zip(sources, [(320, 213), (213, 320)], strict=True):
        response = client.get(source)
        assert response.status_code == 200
        assert response["Content-Type"] == "image/jpeg"
        assert response["Content-Disposition"].startswith("attachment; ")
        with Image.open(io.BytesIO(b"".join(response.streaming_content))) as picture:
            assert picture.format == "JPEG" and picture.size == size
        # Somebody else gets a 404 page for it, and so does a visitor: a link
        # to a private file tells nothing to anybody.
        lost = page(peter).get(source)
        assert lost.status_code == 404 and b"Not found" in lost.content
        asked = Client().get(source)
        assert asked.status_code == 404 and b"Not found" in asked.content


# --- Adding from the form ------------------------------------------------------------


def test_a_photo_is_added_from_the_form_and_the_page_says_what_became_of_each_file(
    trip, private_media
):
    maria = trip.owner
    client = page(maria)
    action, fields = upload_form(shown(client, trip))
    files = [
        file("landscape.jpg"),
        file("broken.png", m.damaged(m.fixture("portrait.png"))),
        file("tiny.png"),
    ]
    response = client.post(action, {**fields, "files": files})
    assert response.status_code == 200
    text = response.content.decode("utf-8")
    assert "2 photos added." in text
    line = '<span class="upload-name">broken.png</span><span class="verdict errors">'
    assert f"{line}{images.CORRUPT}</span>" in text
    assert text.count('class="upload-line"') == 1
    assert COUNT.search(text).group(1) == "2 of 200 photos"
    assert LISTED.findall(text) == ["landscape.jpg · 960×640", "tiny.png · 1×1"]
    assert "<dt>Revision</dt><dd>2</dd>" in text
    assert [asset.name for asset in services.assets_ready(trip)] == ["landscape.jpg", "tiny.png"]
    assert len(stored_files(private_media)) == 6
    # The page that answers carries a form of its own, for the trip as it is.
    assert upload_form(text)[1]["expected_revision"] == "2"
    assert upload_form(text)[1]["idempotency_key"] != fields["idempotency_key"]
    assert NOTICE.search(text) is None


def test_a_page_that_adds_nothing_says_so_and_why(trip, private_media):
    maria = trip.owner
    client = page(maria)
    action, fields = upload_form(shown(client, trip))
    response = client.post(action, {**fields, "files": [file("drawing.jpg", m.svg())]})
    assert response.status_code == 200
    text = response.content.decode("utf-8")
    assert "No photo was added." in text
    assert f'<span class="verdict errors">{images.NOT_A_PHOTO}</span>' in text
    assert "0 of 200 photos" in text and "No photos yet." in text
    assert Asset.objects.count() == 0 and stored_files(private_media) == []


def test_a_form_sent_twice_is_one_request(trip, private_media):
    maria = trip.owner
    client = page(maria)
    action, fields = upload_form(shown(client, trip))
    # A browser that goes back and sends the form again sends all of it again.
    answers = [
        client.post(action, {**fields, "files": [file("landscape.jpg")]}).content for _ in (1, 2)
    ]
    # Both pages say the same of the request; each is drawn anew.
    assert all(b"1 photo added." in answer for answer in answers)
    keys = {upload_form(answer.decode("utf-8"))[1]["idempotency_key"] for answer in answers}
    assert len(keys) == 2 and fields["idempotency_key"] not in keys
    assert Asset.objects.count() == 1 and len(stored_files(private_media)) == 3


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ("no key", services.KEY_MESSAGE),
        ("another revision", "The trip changed since this request was made."),
        ("too many files", services.LIMIT_MESSAGE),
    ],
)
def test_what_the_form_gets_wrong_is_said_and_nothing_is_added(trip, private_media, change, said):
    maria = trip.owner
    client = page(maria)
    action, fields = upload_form(shown(client, trip))
    files = [file("tiny.png")] * 11 if change == "too many files" else [file("tiny.png")]
    if change == "no key":
        fields.pop("idempotency_key")
    if change == "another revision":
        fields["expected_revision"] = "9"
    response = client.post(action, {**fields, "files": files})
    assert response.status_code == 200
    text = response.content.decode("utf-8")
    assert NOTICE.search(text).group(1) == said
    # The page that answers shows the trip as it is, with a form that can be sent.
    assert "0 of 200 photos" in text
    assert upload_form(text)[1]["expected_revision"] == "1"
    assert Asset.objects.count() == 0 and stored_files(private_media) == []


# --- Removing from the form ----------------------------------------------------------


def test_a_photo_is_removed_by_its_form_and_its_files_go(trip, private_media):
    maria = trip.owner
    added_by_the_service(maria, trip, "landscape.jpg", "rotated.jpg")
    client = page(maria)
    (action, fields), _other = remove_forms(shown(client, trip))
    response = client.post(action, fields)
    assert response.status_code == 302 and response.url == reverse("trip", args=[trip.id])
    follow = client.get(response.url)
    assert follow.status_code == 200
    text = follow.content.decode("utf-8")
    assert LISTED.findall(text) == ["rotated.jpg · 640×960"]
    assert COUNT.search(text).group(1) == "1 of 200 photos"
    assert "<dt>Revision</dt><dd>3</dd>" in text
    assert NOTICE.search(text) is None
    (gone,) = Asset.objects.filter(active=False)
    assert gone.name == "landscape.jpg" and gone.removed_at is not None
    assert len(stored_files(private_media)) == 3


def test_a_removal_form_sent_twice_is_one_request(trip, private_media):
    maria = trip.owner
    added_by_the_service(maria, trip, "landscape.jpg")
    client = page(maria)
    ((action, fields),) = remove_forms(shown(client, trip))
    first = client.post(action, fields)
    again = client.post(action, fields)
    assert (first.status_code, again.status_code) == (302, 302)
    text = client.get(again.url).content.decode("utf-8")
    assert "No photos yet." in text and NOTICE.search(text) is None
    assert "<dt>Revision</dt><dd>3</dd>" in text
    assert stored_files(private_media) == []


def test_a_removal_form_made_for_another_revision_removes_nothing_and_says_so(trip, private_media):
    maria = trip.owner
    added_by_the_service(maria, trip, "landscape.jpg")
    client = page(maria)
    ((action, fields),) = remove_forms(shown(client, trip))
    # The page was drawn; the trip moved on somewhere else.
    added_by_the_service(maria, trip, "portrait.png")
    response = client.post(action, fields)
    assert response.status_code == 302
    follow = client.get(response.url)
    text = follow.content.decode("utf-8")
    assert pages.REMOVED_ELSEWHERE in text
    assert LISTED.findall(text) == ["landscape.jpg · 960×640", "portrait.png · 600×900"]
    assert Asset.objects.filter(active=True).count() == 2
    assert len(stored_files(private_media)) == 6


def test_a_removal_form_without_its_key_says_nothing_was_removed(trip, private_media):
    maria = trip.owner
    added_by_the_service(maria, trip, "landscape.jpg")
    client = page(maria)
    ((action, fields),) = remove_forms(shown(client, trip))
    fields.pop("idempotency_key")
    response = client.post(action, fields)
    follow = client.get(response.url)
    assert (response.status_code, follow.status_code) == (302, 200)
    assert pages.FORM_UNREADABLE in follow.content.decode("utf-8")
    assert Asset.objects.filter(active=True).count() == 1
    assert len(stored_files(private_media)) == 3


# --- Who may -------------------------------------------------------------------------


def test_a_visitor_with_a_token_is_asked_to_sign_in_before_the_photos_and_their_removal(
    trip,
):
    """The server asks for the token of a session before the page asks for the
    session. A visitor who has the token — from the sign-in page, as a browser
    does whose session ran out — is sent on to sign in; nothing is taken."""
    maria = trip.owner
    (photo,) = added_by_the_service(maria, trip, "landscape.jpg")
    client = Client(enforce_csrf_checks=True)
    fields = hidden_of(client.get("/accounts/login/").content.decode("utf-8"))
    upload = reverse("trip", args=[trip.id])
    remove = reverse("trip_asset_remove", args=[trip.id, photo["asset_id"]])
    key = str(uuid.uuid4())
    for response in (
        client.get(upload),
        client.post(upload, {**fields, "idempotency_key": key, "files": [file("tiny.png")]}),
        client.post(remove, {**fields, "idempotency_key": key}),
    ):
        assert response.status_code == 302
        assert response.url.startswith("/accounts/login/?next=")
    assert Asset.objects.filter(active=True).count() == 1


def test_the_photos_of_somebody_else_are_not_on_any_page_and_take_nothing(trip, private_media):
    maria = trip.owner
    (photo,) = added_by_the_service(maria, trip, "landscape.jpg")
    peter = page(User.objects.create_user("peter", password=PHRASE))
    # Peter is signed in and has a token of his own — from his own page.
    fields = hidden_of(peter.get("/trips/").content.decode("utf-8"))
    upload = reverse("trip", args=[trip.id])
    remove = reverse("trip_asset_remove", args=[trip.id, photo["asset_id"]])
    key = str(uuid.uuid4())
    shown_page = peter.get(upload)
    added = peter.post(upload, {**fields, "idempotency_key": key, "files": [file("tiny.png")]})
    removed = peter.post(remove, {**fields, "idempotency_key": key})
    for response in (shown_page, added, removed):
        assert response.status_code == 404
        assert b"Not found" in response.content
        assert b"landscape.jpg" not in response.content
    assert Asset.objects.count() == 1 and Asset.objects.filter(active=True).count() == 1
    assert len(stored_files(private_media)) == 3


def test_the_forms_cannot_be_posted_to_without_the_csrf_token(trip, private_media):
    maria = trip.owner
    (photo,) = added_by_the_service(maria, trip, "landscape.jpg")
    client = page(maria)
    upload = reverse("trip", args=[trip.id])
    remove = reverse("trip_asset_remove", args=[trip.id, photo["asset_id"]])
    key = str(uuid.uuid4())
    for response in (
        client.post(upload, {"idempotency_key": key, "files": [file("tiny.png")]}),
        client.post(remove, {"idempotency_key": key}),
    ):
        assert response.status_code == 403
    assert Asset.objects.count() == 1 and len(stored_files(private_media)) == 3


def test_the_pages_take_the_methods_they_take_and_no_other(trip):
    client = page(trip.owner)
    upload = reverse("trip", args=[trip.id])
    remove = reverse("trip_asset_remove", args=[trip.id, uuid.uuid4()])
    # With a token, as a browser that has seen the page sends it.
    shown(client, trip)
    token = client.cookies[settings.CSRF_COOKIE_NAME].value
    assert client.put(upload, HTTP_X_CSRFTOKEN=token).status_code == 405
    assert client.delete(upload, HTTP_X_CSRFTOKEN=token).status_code == 405
    assert client.get(remove).status_code == 405
    assert "text/html" in client.get(upload)["Content-Type"]
