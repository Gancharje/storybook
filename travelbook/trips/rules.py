"""Rules of a trip that both its model and its services apply."""

# Kept apart from the models because the import rules forbid an entry point to
# read another module's models (ADR-0024): a page or an endpoint that needs one
# of these constants reads it here.

NAME_MAX_LENGTH = 120

# The trips one account may hold at once (PR-30): the quota abuse protection
# of the handoff. Deleted trips do not count — a person who removes one makes
# room for the next. The number is the product's, like the batch of an upload
# above: no setting of an environment raises it.
TRIPS_PER_OWNER = 10

# --- Photos (PR-04) ---

# What a person may call an uploaded file: a bare file name, short enough to be
# shown and to be stored as it is.
UPLOAD_NAME_MAX_LENGTH = 255

# Files one request may add. The photos of a trip arrive in batches, each one
# request: a batch is answered file by file, a lost answer is sent again as the
# same request, and the photos already there are never touched. The bound keeps
# one request short (every file is decoded and written inside it), well under
# the thirty seconds a server worker gives a request.
UPLOAD_BATCH_MAX_FILES = 10

# The key that makes a request sent again the same request: 1 to 128 visible
# characters of ASCII, chosen by the client (``Idempotency-Key``).
IDEMPOTENCY_KEY_MAX_LENGTH = 128
IDEMPOTENCY_KEY_SYNTAX = rf"^[!-~]{{1,{IDEMPOTENCY_KEY_MAX_LENGTH}}}$"

# The index of the photos of a trip: a cursor is the id of the last photo of
# one page, and a page holds at most this many (spec/02: cursor and limit).
ASSETS_PAGE_MAX = 200
ASSETS_PAGE_DEFAULT = 60
