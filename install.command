#!/bin/sh
# Copy FUGUE's local source into Herdr. No downloads, login or account changes.
set -eu
cd "$(dirname "$0")"
py=$(/bin/sh extension/data/fg-studio/engine/flow --probe)
"$py" -I -B manage.py install
printf '\n%s\n' '请打开 Herdr，在布局菜单选择「赋格 · FUGUE」，再点左侧的赋格图标。'
