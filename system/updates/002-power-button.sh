#!/usr/bin/env bash
# The power button, of the computer or of a remote, suspends. KDE and GNOME are
# set by the launcher itself; this is for the other desktops. From the next start
# of the computer.
set -e
mkdir -p /etc/systemd/logind.conf.d
printf '[Login]\nHandlePowerKey=suspend\n' > /etc/systemd/logind.conf.d/50-freetvlauncher.conf
