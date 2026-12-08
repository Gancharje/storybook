#!/usr/bin/env bash
# A management command of Django, in the running web container.
#
#   deploy/manage.sh createinvite           an invitation; the code is shown once, here
#   deploy/manage.sh changepassword NAME    a new passphrase for a person who lost theirs
#   deploy/manage.sh shell                  the shell of Django
#
# What the command prints goes to this terminal and nowhere else: an invitation
# code is a credential of a person and must not be copied into a ticket or a
# log. The commands that need a terminal -- one to show the code in, one to
# read an answer from -- are refused without one (docs/runbook.md).

source "$(dirname "$0")/common.sh"

if [ $# -eq 0 ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then
    cat >&2 <<'USAGE'
Usage: deploy/manage.sh COMMAND [ARGUMENT...]
  createinvite           an invitation; the code is shown once
  changepassword NAME    a new passphrase for a person who lost theirs
  shell                  the shell of Django
USAGE
    [ $# -eq 0 ] && exit 2
    exit 0
fi
command="$1"
shift
case "$command" in
    createinvite)
        # The code is a credential shown once: it must land in a terminal,
        # not in a pipe or a file of a script.
        [ -t 1 ] || die "createinvite shows the code once, in a terminal: run it without a pipe or a redirect"
        ;;
    changepassword | shell)
        # The command asks on its standard input.
        [ -t 0 ] || die "$command asks on the terminal: run it from an interactive session"
        ;;
    *)
        ;;
esac
check_prerequisites
is_running web || die "web is not running"
compose exec web python manage.py "$command" "$@"
