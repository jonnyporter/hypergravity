#!/bin/bash
# parts.sh <folder> <file...>: writes <folder>/map.json, which tells swiftc where the parts of each Swift file lie.
# With `-incremental` it then compiles only what changed since the last time, and what depends on it.
parts=$1; shift; mkdir -p "$parts"
{
  echo "{\"\": {\"swift-dependencies\": \"$parts/all.swiftdeps\"}"
  for file in "$@"; do
    part="$parts/${file//\//_}"
    echo ", \"$file\": {\"object\": \"$part.o\", \"swift-dependencies\": \"$part.swiftdeps\", \"dependencies\": \"$part.d\"}"
  done
  echo "}"
} > "$parts/map.json"
