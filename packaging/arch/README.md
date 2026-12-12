# Arch-based distros

No upstream tarball is published yet, so create the source tarball from
this checkout first (from the repository root), then build and install:

```bash
tar --exclude=.git -czf packaging/arch/amazon-music-desktop-0.1.0.tar.gz \
    --transform 's|^|amazon-music-desktop-0.1.0/|' .
cd packaging/arch
makepkg -si
```

`makepkg -si` installs the dependencies (`pyside6`, `qt6-webengine`)
and the package itself (asks for sudo via pacman).

For protected playback you additionally need a host-architecture Widevine
CDM: install `chromium-widevine` from the AUR or `google-chrome`, then use
**Diagnostics → Test CDM session** in the app to verify it loaded.

Works on Arch, Manjaro, EndeavourOS, etc.

Uninstall: `sudo pacman -R amazon-music-desktop`
Profile data in `~/.local/share/amazon-music-desktop` is preserved.
