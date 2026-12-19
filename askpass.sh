#!/bin/sh
# Hands the GitHub token to git without putting it on the command line.
case "$1" in
  Username*) echo "x-access-token" ;;
  *) cat "$SOLARCAM_TOKEN_FILE" ;;
esac
