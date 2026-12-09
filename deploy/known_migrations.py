"""The migrations of a backup that the application of an image does not know.

Used by deploy/restore.sh in a one-off container of the image that will run
the restored database, and by deploy/rollback.sh for the migrations of the
database itself. The code travels on the command line (``python -c``), so the
image needs nothing but the application. The migrations to check come in the
environment variable ``BACKUP_MIGRATIONS``, one per line.

Prints the unknown ones, one per line, and nothing else. No database is opened:
the migrations are read from the code of the image. A migration that a squash
replaced counts as known: the database recorded it as applied before the
squash, and the image carries the squash that covers it.
"""

import os
import sys


def unknown_recorded(loader, recorded) -> list[str]:
    """The recorded names that neither the migration files of the image nor a
    replacement of one of them cover: the values of ``loader.replacements``
    are squashed migrations, and what each one ``replaces`` counts as known."""
    known = {f"{app}.{name}" for app, name in loader.disk_migrations}
    for replacement in loader.replacements.values():
        known |= {f"{app}.{name}" for app, name in replacement.replaces}
    return sorted({line.strip() for line in recorded if line.strip()} - known)


def main() -> int:
    import django

    django.setup()
    from django.db.migrations.loader import MigrationLoader

    loader = MigrationLoader(None, ignore_no_migrations=True)
    for name in unknown_recorded(loader, os.environ.get("BACKUP_MIGRATIONS", "").splitlines()):
        print(name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
