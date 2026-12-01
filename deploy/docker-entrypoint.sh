#!/bin/sh
# Apply migrations (serialized by an advisory lock, so web and worker can start
# together), then run the requested `claims` command.
set -eu
claims migrate
exec claims "$@"
