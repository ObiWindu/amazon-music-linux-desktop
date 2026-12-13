# Installation

Releases are published on GitHub:
<https://github.com/ObiWindu/amazon-music-linux-desktop/releases>
Automatic main-branch releases are versioned `0.1.<run_number>`
(e.g. `amazon-music-desktop-0.1.23-1`), which sorts above `0.1.0` and
below the next minor release in RPM, Debian, and Arch ordering, so a
newer release installs as a normal upgrade. (The earlier `0.0.x`
automatic scheme sorted below `0.1.0` forever and could never upgrade
anyone; if you have a `0.0.x` build installed, `0.1.x` still upgrades
it.) There is no package repository yet — to upgrade, download the
newest asset and reinstall it.

```bash
gh release download --latest --pattern '<asset-glob>'   # per distro below
```

## Fedora Asahi Remix (AArch64)
```
gh release download --latest --pattern '*.rpm'
sudo dnf install ./amazon-music-desktop-*.rpm
```

## Debian / Ubuntu
```
gh release download --latest --pattern '*.deb'
sudo apt install ./amazon-music-desktop_*_all.deb
```

## Arch Linux
```
gh release download --latest --pattern '*.pkg.tar.zst'
sudo pacman -U amazon-music-desktop-*.pkg.tar.zst
```
For protected playback, also install a Widevine CDM (`chromium-widevine`
from the AUR, or `google-chrome`) and verify with Diagnostics →
Test CDM session. See `packaging/arch/README.md`.

Local Arch build from a checkout instead of a release asset:
```
tar --exclude=.git -czf packaging/arch/amazon-music-desktop-0.1.0.tar.gz \
    --transform 's|^|amazon-music-desktop-0.1.0/|' .
cd packaging/arch && makepkg -si
```
(Use the `pkgver` from `packaging/arch/PKGBUILD` in the tarball name if
it has been bumped.)

## Source
```
PYTHONPATH=src python3 -m amazon_music_desktop
```

## Private RPM with bundled Widevine
An aarch64 RPM built with `--define 'bundled_cdm <path>'` installs the CDM
under `/usr/lib64/amazon-music-desktop/WidevineCdm/`. The app discovers it
automatically. This build is for local use only; Google's Widevine license
prohibits redistribution. See `packaging/widevine/README.md` for the build
command.

## Uninstall
```
sudo dnf remove amazon-music-desktop        # Fedora
sudo apt remove amazon-music-desktop        # Debian/Ubuntu
sudo pacman -R amazon-music-desktop         # Arch
```
Profile data in ~/.local/share/amazon-music-desktop is preserved.
