#!/bin/sh
export HOME="/home/max"
export XDG_CONFIG_HOME="/home/max/.config"
export XDG_DATA_HOME="/home/max/.local/share"
exec /usr/local/bin/brave "$@"
