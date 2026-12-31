#!/bin/sh
# Download the SoundFonts and add the app to the Lapis launcher. Safe to run again.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
fonts="${GROOVEBOX_DATA:-$HOME/.local/share/lapis-groovebox}/soundfonts"
apps="$HOME/.config/lapis-launcher/apps"

fetch() { # file, sha256, url
    if [ -f "$fonts/$1" ] && echo "$2  $fonts/$1" | sha256sum --check --status; then
        echo "$1 is already installed"
        return
    fi
    echo "Downloading $1"
    curl --fail --location --progress-bar --output "$fonts/$1.part" "$3"
    if ! echo "$2  $fonts/$1.part" | sha256sum --check --status; then
        rm -f "$fonts/$1.part"
        echo "$1 does not match the expected checksum; not installed" >&2
        exit 1
    fi
    mv "$fonts/$1.part" "$fonts/$1"
}

mkdir -p "$fonts" "$apps"
fetch GeneralUser-GS.sf2 9575028c7a1f589f5770fccc8cff2734566af40cd26ed836944e9a5152688cfe \
    https://raw.githubusercontent.com/mrbumpy409/GeneralUser-GS/main/GeneralUser-GS.sf2
fetch MuseScore_General.sf2 ee51d2c4b1525e70f19a45909c4fd7a2e26d91d115fa89dbf5a6bc413d8b9bf3 \
    https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/MuseScore_General.sf2

sed "s|^cwd = .*|cwd = \"$here\"|" "$here/groovebox.toml" > "$here/.groovebox.toml"
if cmp -s "$here/.groovebox.toml" "$here/groovebox.toml" || [ "$here" = "$HOME/git/LapisGroovebox" ]; then
    rm "$here/.groovebox.toml"
else
    mv "$here/.groovebox.toml" "$here/groovebox.toml"
fi
ln -sfn "$here/groovebox.toml" "$apps/groovebox.toml"
echo "Done. Open Groovebox from the launcher."
