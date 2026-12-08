"""The migrations of a backup that the application of an image does not know.

Used by deploy/restore.sh in a one-off container of the image that will run
the restored database. The code travels on the command line (``python -c``),
so the image needs nothing but the application. The migrations the backup
records as applied come in the environment variable ``BACKUP_MIGRATIONS``, one
per line.

Prints the unknown ones, one per line, and nothing else. No database is opened:
the migrations are read from the code of the image.
"""

import os
import sys


def main() -> int:
    import django

    django.setup()
    from django.db.migrations.loader import MigrationLoader

    loader = MigrationLoader(None, ignore_no_migrations=True)
    known = {f"{app}.{name}" for app, name in loader.disk_migrations}
    recorded = os.environ.get("BACKUP_MIGRATIONS", "").splitlines()
    unknown = {line.strip() for line in recorded if line.strip()} - known
    for name in sorted(unknown):
        print(name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
