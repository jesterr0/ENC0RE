#!/bin/sh
# Apply migrations (serialized by an advisory lock, so web and worker can start
# together), then run the requested `enc0re` command.
set -eu
enc0re migrate
exec enc0re "$@"
