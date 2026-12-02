#!/bin/sh
# Refuse to start with a missing or incompatible extension, apply migrations
# (serialized by an advisory lock, so web and worker can start together), then
# run the requested `enc0re` command.
set -eu
enc0re check
enc0re migrate
exec enc0re "$@"
