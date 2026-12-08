#!/usr/bin/env bash
# A management command of Django, in the running web container.
#
#   deploy/manage.sh createinvite           an invitation; the code is shown once, here
#   deploy/manage.sh changepassword NAME    a new passphrase for a person who lost theirs
#   deploy/manage.sh shell                  the shell of Django
#
# What the command prints goes to this terminal and nowhere else: an invitation
# code is a credential of a person and must not be copied into a ticket or a log.

source "$(dirname "$0")/common.sh"

if [ $# -eq 0 ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then
    cat >&2 <<'USAGE'
Usage: deploy/manage.sh COMMAND [ARGUMENT...]
  createinvite           an invitation; the code is shown once
  changepassword NAME    a new passphrase for a person who lost theirs
  shell                  the shell of Django
USAGE
    exit 2
fi
check_prerequisites
is_running web || die "web is not running"
compose exec web python manage.py "$@"
