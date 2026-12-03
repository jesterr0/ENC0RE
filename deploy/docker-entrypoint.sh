#!/bin/sh
# `enc0re web` and `enc0re worker` check the enabled extensions and apply
# migrations themselves before starting (serialized by an advisory lock, so
# both can start together). Other commands run as given.
set -eu
exec enc0re "$@"
