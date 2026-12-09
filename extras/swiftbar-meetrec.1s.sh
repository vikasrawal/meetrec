#!/bin/bash
# <swiftbar.title>meetrec</swiftbar.title>
# <swiftbar.desc>Start/stop meetrec recordings from the macOS menu bar.</swiftbar.desc>
# <swiftbar.hideRunInTerminal>true</swiftbar.hideRunInTerminal>
# <swiftbar.hideLastUpdated>true</swiftbar.hideLastUpdated>
#
# meetrec menu-bar item for SwiftBar (https://swiftbar.app), macOS only,
# EXPERIMENTAL. The "1s" in the file name makes SwiftBar refresh it every
# second (for the timer).
#
# Install:
#   1. brew install swiftbar   (then start it once and choose a plugin folder)
#   2. cp swiftbar-meetrec.1s.sh "<plugin folder>/" && chmod +x "<plugin folder>/swiftbar-meetrec.1s.sh"
#   3. The first recording asks for microphone access for SwiftBar: allow it.
#
# Menu: Start/Stop recording, Choose devices…, Open notes file. Colours and
# style come from [statusbar] in ~/.config/meetrec/config.toml.

# Menu-bar apps don't get your shell's PATH: add Homebrew (ffmpeg, pandoc).
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
MEETREC="${MEETREC:-$HOME/.local/bin/meetrec}"

exec "$MEETREC" status --swiftbar
