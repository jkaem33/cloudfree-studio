#!/bin/sh
# The .deb package after its files are in place: the AppArmor profile that lets Offline and Enterprise make a network
# of their own (see the comment in the profile). Without it Studio still installs and runs as Standard.
set -e

PROFILE=/etc/apparmor.d/cloudfree-studio

if [ "$1" = "configure" ] && [ -e /etc/apparmor.d/abi/4.0 ]; then
    # Older systems do not know `userns`, do not need the profile, and would report an error at every start.
    install -m 0644 /usr/share/cloudfree-studio/cloudfree-studio.apparmor "$PROFILE"
    if [ "$(cat /sys/module/apparmor/parameters/enabled 2>/dev/null)" = "Y" ] && command -v apparmor_parser >/dev/null; then
        apparmor_parser -r -T -W "$PROFILE" ||
            echo "cloudfree-studio: AppArmor did not take the profile; Offline and Enterprise may not start." >&2
    fi
fi

exit 0
