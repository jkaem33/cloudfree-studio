#!/bin/sh
# The .deb package after its files are gone: take the AppArmor profile back. An upgrade keeps it.
set -e

PROFILE=/etc/apparmor.d/cloudfree-studio

case "$1" in
remove | purge)
    if [ -e "$PROFILE" ]; then
        if [ "$(cat /sys/module/apparmor/parameters/enabled 2>/dev/null)" = "Y" ] && command -v apparmor_parser >/dev/null; then
            apparmor_parser -R "$PROFILE" || true
        fi
        rm -f "$PROFILE"
    fi
    ;;
esac

exit 0
